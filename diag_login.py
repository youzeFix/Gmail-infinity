#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
diag_login.py — 打开 Google 登录页，抓页面真实状态（URL/文本/输入框/截图）
"""
import asyncio
import os
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.stdout.reconfigure(encoding="utf-8")

import logging
logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s %(levelname)-7s %(message)s",
                    datefmt="%H:%M:%S")
log = logging.getLogger("diag_login")

from config.settings import Config
from core.stealth_browser import PlaywrightStealthManager

PROXY = sys.argv[1] if len(sys.argv) > 1 else "127.0.0.1:7897"

state_moved = False
for f in ["data/browser_state.json", "data/browser_state_fp.json"]:
    if os.path.exists(f):
        shutil.move(f, f + ".bak")
        state_moved = True


async def run():
    Config.HEADLESS_MODE = False
    manager = PlaywrightStealthManager()
    if not await manager.initialize(proxy=PROXY, is_premium=False):
        return 1
    page = manager.page
    try:
        await page.goto("https://accounts.google.com/signin/v2/identifier"
                        "?flowName=GlifWebSignIn&hl=en",
                        timeout=45000, wait_until="domcontentloaded")
        # 耐心等最多 40 秒，每 5 秒报一次状态
        import time
        t0 = time.time()
        while time.time() - t0 < 40:
            info = await page.evaluate("""() => ({
                inputs: Array.from(document.querySelectorAll('input')).map(i => ({
                    type: i.type, id: i.id, name: i.name, visible: !!(
                        i.offsetWidth || i.offsetHeight)})),
                text: (document.body ? document.body.innerText : '')
                      .slice(0, 400),
                url: location.href,
                frames: Array.from(document.querySelectorAll('iframe'))
                             .map(f => f.src.slice(0, 80))
            })""")
            n_vis = sum(1 for i in info["inputs"] if i["visible"])
            log.info(f"[{int(time.time()-t0):>2}s] 可见输入框={n_vis} "
                     f"url={info['url'][:80]}")
            if n_vis:
                break
            await page.wait_for_timeout(5000)

        log.info("=== 最终页面状态 ===")
        log.info(f"URL: {info['url']}")
        log.info(f"输入框: {info['inputs']}")
        log.info(f"iframe: {info['frames']}")
        log.info(f"页面文本: {info['text'][:400]}")
        await page.screenshot(path="data/diag_login.png")
        log.info("截图: data/diag_login.png")
        await page.wait_for_timeout(3000)
    finally:
        await manager.close()
        if state_moved:
            for f in ["data/browser_state.json", "data/browser_state_fp.json"]:
                bak = f + ".bak"
                if os.path.exists(bak):
                    shutil.move(bak, f)
            log.info("持久化画像已复原")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(run()))
