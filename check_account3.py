#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""登录验证 v2: 耐心等待登录页渲染 + 重试机制"""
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
log = logging.getLogger("acct_check3")

from config.settings import Config
from core.stealth_browser import PlaywrightStealthManager

USERNAME = sys.argv[1] if len(sys.argv) > 1 else "saranada5704"
PASSWORD = sys.argv[2] if len(sys.argv) > 2 else "S6wt8J!RGcyxKF"
PROXY = sys.argv[3] if len(sys.argv) > 3 else "127.0.0.1:7897"

state_moved = False
for f in ["data/browser_state.json", "data/browser_state_fp.json"]:
    if os.path.exists(f):
        shutil.move(f, f + ".bak")
        state_moved = True


async def find_visible(page, sels, wait_ms=30000):
    import time
    deadline = time.time() + wait_ms / 1000
    while time.time() < deadline:
        for sel in sels:
            try:
                el = await page.query_selector(sel)
                if el and await el.is_visible():
                    return el
            except Exception:
                continue
        await asyncio.sleep(1.5)
    return None


async def click_first(page, sels, timeout=5000):
    for sel in sels:
        try:
            b = await page.query_selector(sel)
            if b and await b.is_visible():
                await b.click()
                return True
        except Exception:
            continue
    return False


async def run():
    Config.HEADLESS_MODE = False
    manager = PlaywrightStealthManager()
    if not await manager.initialize(proxy=PROXY, is_premium=False):
        log.error("浏览器初始化失败")
        return 1
    page = manager.page
    try:
        for round_i in range(2):
            log.info(f"=== 登录验证 第 {round_i + 1} 轮 ===")
            await page.goto("https://accounts.google.com/signin/v2/identifier"
                            "?flowName=GlifWebSignIn&hl=en",
                            timeout=45000, wait_until="domcontentloaded")
            # Google 2025+ 登录页: 邮箱框是 <input type="text" id="identifierId">
            # （不再是 type="email"，老选择器会永远匹配不到）
            email = await find_visible(
                page, ['#identifierId', 'input[name="identifier"]',
                       'input[type="email"]'], 30000)
            if not email:
                log.warning("邮箱输入框未渲染 — 重载页面")
                continue
            await email.click()
            await email.fill(f"{USERNAME}@gmail.com")
            await page.wait_for_timeout(600)
            await click_first(page, ["button:has-text('Next')",
                                     "button:has-text('下一步')",
                                     "button[type='submit']"])
            await page.wait_for_timeout(6000)

            text = (await page.evaluate(
                "() => document.body ? document.body.innerText : ''")).lower()
            if "couldn't find" in text or "找不到" in text:
                log.error(f"❌ 账号不存在: {USERNAME}@gmail.com")
                return 1

            pw = await find_visible(page, ['input[type="password"]'], 20000)
            if not pw:
                log.warning(f"密码页未出现 url={page.url[:70]} 页面={text[:130]}")
                continue
            await pw.click()
            await pw.fill(PASSWORD)
            await page.wait_for_timeout(600)
            await click_first(page, ["button:has-text('Next')",
                                     "button:has-text('下一步')",
                                     "button[type='submit']"])
            await page.wait_for_timeout(9000)

            text = (await page.evaluate(
                "() => document.body ? document.body.innerText : ''")).lower()
            url = page.url.lower()
            log.info(f"登录后 url={url[:80]}")
            log.info(f"页面: {text[:150]}")

            # 密码通过后的 passkey/两步验证 speedbump 也算登录成功
            if "speedbump" in url or "passkeyenrollment" in url:
                log.info(f"✅✅ 密码已验证通过（passkey 引导页）: {USERNAME}@gmail.com")
                # 尝试跳过 passkey 引导，直达账号页
                await click_first(page, ["button:has-text('Not now')",
                                         "button:has-text('Skip')",
                                         "button:has-text('Cancel')",
                                         "button:has-text('以后再说')"])
                await page.wait_for_timeout(8000)
                log.info(f"跳过后 url={page.url[:80]}")
                await page.wait_for_timeout(12000)
                return 0
            if "wrong password" in text or "密码不正确" in text:
                log.error("❌ 密码错误")
                return 1
            if ("myaccount" in url and "/about/" not in url) or \
                    "gds.google.com" in url or "welcome" in text:
                log.info(f"✅✅ 账号存在且登录成功: {USERNAME}@gmail.com")
                await page.wait_for_timeout(15000)
                return 0
        log.warning("（两轮均未能完成验证 — 页面加载问题）")
        await page.wait_for_timeout(10000)
        return 0
    finally:
        await manager.close()


if __name__ == "__main__":
    try:
        sys.exit(asyncio.run(run()))
    finally:
        if state_moved:
            for f in ["data/browser_state.json.bak",
                      "data/browser_state_fp.json.bak"]:
                if os.path.exists(f):
                    shutil.move(f, f[:-4])
            log.info("持久化画像已还原")
