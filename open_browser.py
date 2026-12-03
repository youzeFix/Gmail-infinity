#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
open_browser.py — 打开注册用的隐身浏览器（手动操作模式）

用途:
    登录刚注册的账号、补辅助邮箱/辅助电话、Google 后台手动操作。
    复用注册流程同一套 Playwright 隐身配置 + 持久化画像，关窗即存档。

用法:
    python open_browser.py                       # 默认 myaccount.google.com/security
    python open_browser.py --url https://...     # 指定起始页
    python open_browser.py --proxy 127.0.0.1:7897
"""
import argparse
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.stdout.reconfigure(encoding="utf-8")

import logging
logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s %(levelname)-7s %(message)s",
                    datefmt="%H:%M:%S")
log = logging.getLogger("open_browser")

from config.settings import Config
from core.stealth_browser import PlaywrightStealthManager


async def run(args):
    Config.HEADLESS_MODE = False
    manager = PlaywrightStealthManager()
    if not await manager.initialize(proxy=args.proxy, is_premium=False):
        log.error("浏览器初始化失败")
        return 1
    page = manager.page
    # 窗口尺寸：视口取实际屏幕大小（指纹档位可能比屏幕大，导致窗口超屏）
    try:
        if sys.platform == "win32":
            import ctypes
            user32 = ctypes.windll.user32
            scr_w, scr_h = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
        else:
            scr_w, scr_h = 1920, 1080
        await page.set_viewport_size({"width": max(1100, scr_w - 24),
                                      "height": max(640, scr_h - 170)})
        log.info(f"视口已调整为屏幕大小: {scr_w - 24}x{scr_h - 170}")
    except Exception as e:  # noqa: BLE001
        log.warning(f"视口调整失败: {e}")
    log.info("浏览器已打开（有头模式）— 请手动操作，关窗即自动存档")

    url = args.url or "https://myaccount.google.com/security"
    try:
        await page.goto(url, timeout=45000, wait_until="domcontentloaded")
    except Exception as e:  # noqa: BLE001
        log.warning(f"打开 {url} 失败: {e} — 可手动输入网址")

    # 简要状态提示
    try:
        await page.wait_for_timeout(4000)
        text = await page.evaluate(
            "() => document.body ? document.body.innerText.slice(0,200) : ''")
        log.info(f"当前页: {page.url[:80]}")
        log.info(f"页面: {text[:160]}")
    except Exception:
        pass

    # 定期快照登录态（用户随时关窗/杀进程都不会丢）
    STATE = os.path.join("data", "browser_state.json")
    os.makedirs("data", exist_ok=True)

    async def snapshot(tag=""):
        try:
            await page.context.storage_state(path=STATE)
            log.info(f"登录态快照已保存 {tag}({STATE})")
        except Exception as e:  # noqa: BLE001
            log.warning(f"快照失败（会话可能已关）: {e}")

    await snapshot("(初始)")
    print("\n" + "=" * 60)
    print("提示:")
    print("  · 最近注册账号: laurenrobinson4980@gmail.com")
    print("    密码        : h2gPVi15gKMoY*")
    print("  · 补辅助邮箱入口: 安全性 → 恢复电子邮件")
    print("  · 登录态每 20 秒自动快照，关窗不丢")
    print("=" * 60 + "\n")

    # 保持运行直到用户关窗；每 20 秒存一次登录态
    try:
        while True:
            await asyncio.sleep(20)
            await snapshot()
            if page.is_closed():
                break
            try:
                if not page.context.pages:
                    break
            except Exception:
                break
    except KeyboardInterrupt:
        pass
    log.info("浏览器关闭 — 最后一次快照…")
    await snapshot("(退出)")
    await manager.close()
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--proxy", default="127.0.0.1:7897")
    ap.add_argument("--url", default=None)
    return asyncio.run(run(ap.parse_args()))


if __name__ == "__main__":
    sys.exit(main())
