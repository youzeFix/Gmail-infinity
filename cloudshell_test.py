#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
cloudshell_test.py — 在原仓设计的场景（Cloud Shell Verify，已登录账号）中
实测移植版降级协议（core/qr_downgrade.py）是否有效。

流程：
  1. 打开 console.cloud.google.com —— 您手动登录 Google 账号
  2. 脚本检测到 Cloud Shell 图标后自动点击
  3. 自动点击底部弹窗的 Verify 按钮
  4. QR 验证页出现后执行降级注入（[3,null,4]）
  5. 按扩展逻辑跳转 uplevelingstep/selection（iPad Mini 环境）
  6. 检查是否渲染 "Text message" 短信表单 —— 这就是原仓机制有效与否的证据

用法：
    python cloudshell_test.py --proxy 127.0.0.1:7897
"""
import argparse
import asyncio
import logging
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s %(levelname)-7s %(message)s",
                    datefmt="%H:%M:%S")
log = logging.getLogger("cloudshell_test")

from config.settings import Config
from core.stealth_browser import PlaywrightStealthManager
from core.qr_downgrade import (
    extract_qr_url, inject_fallback_state, build_selection_url,
    _installed_route, _apply_cdp_ua, select_sms_option,
)

SHELL_BTN_SELECTORS = [
    'button[aria-label*="Cloud Shell" i]',
    'button[mattooltip*="Cloud Shell"]',
    '[id*="cloudshell"]',
    'button[aria-label*="终端" i]',
]


def banner(msg):
    print("\n" + "=" * 66, flush=True)
    print(">>> " + msg, flush=True)
    print("=" * 66, flush=True)


async def page_lower(page):
    try:
        return (await page.evaluate(
            "() => document.body ? document.body.innerText : ''")).lower()
    except Exception:
        return ""


async def run(args):
    Config.HEADLESS_MODE = False

    manager = PlaywrightStealthManager()
    if not await manager.initialize(proxy=args.proxy, is_premium=False):
        log.error("浏览器初始化失败")
        return 1
    page = manager.page
    context = page.context

    # 修正窗口尺寸：视口取实际屏幕大小（指纹档位可能比屏幕大）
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
    except Exception as e:
        log.warning(f"视口调整失败: {e}")

    log.info("打开 Cloud Console — 请您在浏览器中登录 Google 账号")
    try:
        await page.goto("https://console.cloud.google.com/", timeout=60000,
                        wait_until="domcontentloaded")
    except Exception as e:
        log.warning(f"首页加载超时（继续等待登录）: {e}")

    # ── 等待登录完成：Cloud Shell 按钮出现（最长 15 分钟） ──────────
    banner("请您在浏览器中登录 Google 账号（脚本检测到 Cloud Shell 图标后自动继续）")
    deadline = time.time() + 900
    last_diag = 0.0
    while time.time() < deadline:
        for sel in SHELL_BTN_SELECTORS:
            try:
                el = await page.query_selector(sel)
                if el and await el.is_visible():
                    deadline = 0
                    break
            except Exception:
                continue
        if deadline == 0:
            break
        # 页面可能要求接受条款
        try:
            accept = await page.query_selector(
                "button:has-text('I agree'), button:has-text('Accept')")
            if accept and await accept.is_visible():
                await accept.click()
                await page.wait_for_timeout(1500)
        except Exception:
            pass
        now = time.time()
        if now - last_diag > 30:
            text = await page_lower(page)
            log.info(f"[等待登录] url={page.url[:85]}")
            log.info(f"[等待登录] 页面: "
                     f"{' | '.join(text.splitlines()[:3])[:120]}")
            last_diag = now
        await asyncio.sleep(3)
    else:
        log.error("10 分钟内未检测到 Cloud Shell 图标（可能未登录成功）")
        return 1
    log.info("✅ 已登录并检测到 Cloud Shell 图标")

    # ── 点击 Cloud Shell 图标 ──────────────────────────────────────
    clicked = False
    for sel in SHELL_BTN_SELECTORS:
        try:
            el = await page.query_selector(sel)
            if el and await el.is_visible():
                await el.click()
                clicked = True
                break
        except Exception:
            continue
    if not clicked:
        log.error("Cloud Shell 图标点击失败 — 请手动点击")
    else:
        log.info("已点击 Cloud Shell 图标，等待 Verify 弹窗…")

    # ── 等待并点击 Verify 按钮（最长 90 秒） ────────────────────────
    verify_clicked = False
    deadline = time.time() + 90
    while time.time() < deadline and not verify_clicked:
        # Verify 可能出现在主页面或 iframe/对话框中
        try:
            btns = await page.query_selector_all("button, a")
            for b in btns:
                try:
                    t = (await b.inner_text()).strip()
                    if t == "Verify" and await b.is_visible():
                        await b.click()
                        verify_clicked = True
                        break
                except Exception:
                    continue
        except Exception:
            pass
        if not verify_clicked:
            await asyncio.sleep(2)
    if not verify_clicked:
        log.error("未找到 Verify 按钮 — 请手动点击 Verify")
        # 继续等待 QR 页出现（用户可能手动点了）
    else:
        log.info("已点击 Verify，等待 QR 验证页…")

    # ── 等 QR 页出现（新标签页或当前页；等待期间您可手动操作） ──────
    log.info("等待 QR 验证页出现（最长 10 分钟 — 期间请手动点击 Cloud Shell 图标 "
             "[>_] 和 Verify 按钮）")
    qr_page = None
    deadline = time.time() + 600
    last_diag = 0.0
    while time.time() < deadline and qr_page is None:
        # 当前页
        if "challenge" in page.url.lower() or "/signin/" in page.url.lower():
            qr_page = page
            break
        # 新标签页
        for p in context.pages:
            u = p.url.lower()
            if "challenge/iap/qrcode" in u or ("/v3/signin/challenge" in u
                                               and p is not page):
                qr_page = p
                break
        if qr_page is None:
            now = time.time()
            if now - last_diag > 30:
                log.info(f"[等待QR页] url={page.url[:85]} "
                         f"tabs={len(context.pages)}")
                last_diag = now
            await asyncio.sleep(2)
    if qr_page is None:
        log.error("未检测到 QR 验证页")
        return 1
    log.info(f"QR 页已出现: {qr_page.url[:90]}")

    # 等 QR 渲染完成
    await qr_page.wait_for_timeout(5000)

    # ── 执行降级（扩展同款：同页跳转 selection） ────────────────────
    banner("开始降级：解码 QR → 注入 [3,null,4] → 跳转 selection")
    try:
        await _installed_route(context)
        await _apply_cdp_ua(qr_page)
        qr_url = await extract_qr_url(qr_page)
        log.info(f"QR 解码成功: {qr_url[:80]}")

        rid, yd_resp, tl, resolved, consent = await inject_fallback_state(
            qr_page, qr_url)
        if "[3,null,4]" not in yd_resp.replace(" ", ""):
            log.error(f"服务端未接受回退状态: {yd_resp[:150]}")
            return 1
        log.info(f"[3,null,4] 注入成功 (rid={rid})")

        target = build_selection_url(qr_page.url)
        log.info(f"跳转 selection: {target[:100]}")
        await qr_page.goto(target, timeout=30000, wait_until="domcontentloaded")

        # 跳转后可能经过 signin/continue 中转（会话校验），轮询最多 60 秒
        has_sms_form = False
        has_phone_input = False
        deadline = time.time() + 60
        while time.time() < deadline:
            await qr_page.wait_for_timeout(5000)
            text = await page_lower(qr_page)
            has_sms_form = (
                await qr_page.locator("input[type='radio']").count() > 0
                or "text message" in text
                or "get a verification code" in text
            )
            has_phone_input = bool(await qr_page.query_selector(
                "input[type='tel']"))
            if has_sms_form or has_phone_input:
                break
            log.info(f"[selection 轮询] url={qr_page.url[:80]}")

        log.info(f"[selection 页快照] {text[:400].replace(chr(10), ' | ')}")

        if has_sms_form or has_phone_input:
            banner("🎉 原仓机制在移植版中确认有效 — 短信表单已渲染！")
            log.info("您可以直接在页面里完成短信验证（浏览器保持打开）")
            if args.keep_open:
                while True:
                    await asyncio.sleep(3600)
            else:
                await qr_page.wait_for_timeout(600000)
            return 0
        else:
            banner("❌ selection 页未渲染短信表单 — 原仓机制可能已失效")
            log.info(f"最终 URL: {qr_page.url}")
            if args.keep_open:
                while True:
                    await asyncio.sleep(3600)
            else:
                await qr_page.wait_for_timeout(600000)
            return 1

    except Exception as e:
        log.error(f"降级过程出错: {e}")
        if args.keep_open:
            while True:
                await asyncio.sleep(3600)
        return 1


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    parser = argparse.ArgumentParser(description="Cloud Shell 场景降级实测")
    parser.add_argument("--proxy", default=None,
                        help="代理，格式 host:port 或 host:port:user:pass")
    parser.add_argument("--keep-open", action="store_true",
                        help="结束后保持浏览器打开")
    args = parser.parse_args()
    try:
        sys.exit(asyncio.run(run(args)))
    except KeyboardInterrupt:
        sys.exit(130)


if __name__ == "__main__":
    main()
