#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
semi_auto_test.py — 半自动端到端测试（专注 Google）

流程分工：
  [自动] 打开真实 Google 注册页 → 姓名 → 生日/性别 → 用户名 → 密码
  [自动] 遇到 QR 验证 → 自动 QR→SMS 降级 (core/qr_downgrade.py 移植自
         google-qr-sms-helper) → 自动勾选 "Text message"
  [自动] 在手机号输入页填入你指定的手机号（默认 13503296855，自动加 +86）
  [手动] *** 浏览器窗口交给您，手动输入收到的 6 位短信验证码 ***
  [自动] 脚本轮询检测到验证码已填好后自动接管：点击 Next/Verify →
         校验结果 → 处理条款页(I agree) / 补充信息页(Skip) →
         用 myaccount.google.com 确认账号创建成功 → 保存记录

用法：
    python semi_auto_test.py
    python semi_auto_test.py --phone 13503296855
    python semi_auto_test.py --proxy 127.0.0.1:7890
    python semi_auto_test.py --proxy host:port:user:pass --keep-open

注意：浏览器以有头模式打开（不要最小化），全程不要关闭它。
"""
import argparse
import asyncio
import base64
import http.server
import io
import json
import logging
import os
import socket
import threading
import random
import re
import string
import sys
import time
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-7s %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("semi_auto")

from config.settings import Config
from core.stealth_browser import PlaywrightStealthManager
from core.qr_downgrade import start_sms_verification, extract_qr_url, select_sms_option
from core.phone_bypass import (
    detect_page_type, QR_SIGNALS,
    PHONE_INPUT_SELECTORS, CODE_INPUT_SELECTORS, SKIP_SELECTORS,
    _try_click, _find_input,
)

# 手机号页 / 验证码页 的下一步按钮
SEND_SELECTORS = [
    "button:has-text('Next')", "button:has-text('التالي')",
    "button:has-text('Send')", "button:has-text('إرسال')",
    "button[type='submit']",
]
VERIFY_SELECTORS = [
    "button:has-text('Verify')", "button:has-text('تحقق')",
    "button:has-text('Next')", "button:has-text('التالي')",
    "button:has-text('Confirm')", "button:has-text('تأكيد')",
    "button[type='submit']",
]
# 剩余流程按钮（条款 / 个性化 / 恢复邮箱提示等）
TERMS_SELECTORS = [
    "button:has-text('I agree')", "button:has-text('أوافق')",
    "button:has-text('Agree')", "button:has-text('Accept')",
    "button:has-text(\"Yes, I'm in\")", "button:has-text('Confirm')",
    "button:has-text('Next')", "button:has-text('التالي')",
    "button:has-text('Continue')", "button:has-text('متابعة')",
]
# 强成功信号（signup 页脚的 Privacy/Terms 链接不算）
STRONG_SUCCESS = [
    "welcome to google", "choose your settings",
    "review your account info", "مرحبًا بك في google",
]
CODE_ERROR_SIGNALS = [
    "wrong code", "incorrect code", "didn't work", "code is invalid",
    "that code", "الرمز غير صحيح", "try again", "enter a valid code",
    "you've entered the wrong", "expired",
]
INSECURE_SIGNALS = [
    "this browser or app may not be secure",
    "browser or app may not be secure",
]

# 读取验证码输入框当前值的 JS（含 upleveling 页面的 tel 输入兜底）
CODE_VALUE_JS = """() => {
  const sels = %s;
  for (const s of sels) {
    const el = document.querySelector(s);
    if (el && el.offsetParent !== null) {
      const v = (el.value || '').trim();
      if (v) return v;
    }
  }
  // 兜底：页面上可见的 tel/otp 输入框 — 但仅当页面确实在讲 "code"
  const bodyText = document.body ? document.body.innerText.toLowerCase() : '';
  if (!/code|رمز/.test(bodyText)) return '';
  const tel = Array.from(document.querySelectorAll('input[type=tel], input[autocomplete=one-time-code]'))
      .find(el => el.offsetParent !== null);
  if (tel) return (tel.value || '').trim();
  return '';
}""" % json.dumps(CODE_INPUT_SELECTORS)


def is_success(text_lower, url):
    url = url.lower()
    if "myaccount.google.com" in url and "/about/" not in url:
        return True
    if "mail.google.com" in url:
        return True
    if "welcome to google" in text_lower or "مرحبًا بك في google" in text_lower:
        return True
    # 注册收尾页（GMS 扫码成功后才会到达）
    if "review your account info" in text_lower and "signup" not in url:
        return True
    return False


# ══════════════════════════════════════════════════════════════════════════════
# 小工具
# ══════════════════════════════════════════════════════════════════════════════

# ── GMS 原生认证扫码支持 ──────────────────────────────────────────
GMS_STATE = {"intent_url": None}
GMS_SERVER_PORT = 8899


def _get_lan_ip():
    """获取本机局域网 IP（手机需与 PC 同一 WiFi）"""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


class _GmsHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        intent = GMS_STATE.get("intent_url") or ""
        if not intent:
            self.send_response(503)
            self.end_headers()
            self.wfile.write("intent URL 尚未就绪".encode())
            return
        html = ("<!doctype html><html><head><meta charset='utf-8'>"
                "<meta name='viewport' content='width=device-width,"
                "initial-scale=1'></head><body style='font-family:sans-serif;"
                "text-align:center;padding-top:40px'>"
                "<h2>正在启动 Google 设备验证…</h2>"
                "<p>如未自动跳转，请点击下方按钮</p>"
                f"<p><a style='font-size:20px' href='{intent}'>"
                "▶ 打开 Google 设备验证</a></p>"
                "<script>window.location.href='" + intent + "';</script>"
                "</body></html>")
        data = html.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


ADB_BIN = (r"C:\Users\yozl\AppData\Local\Microsoft\WinGet\Packages"
           r"\Google.PlatformTools_Microsoft.Winget.Source_8wekyb3d8bbwe"
           r"\platform-tools\adb.exe")

# 页面上 intent:// 设备流 anchor 的提取 JS（devicephoneverification/begin）
_JS_INTENT_ANCHOR = """() => {
    for (const a of document.querySelectorAll('a[href^="intent://"]')) {
        const h = a.getAttribute('href') || '';
        if (h.includes('devicephoneverification/begin'))
            return h;
    }
    return null;
}"""


def _intent_from_https(url):
    """https://…/devicephoneverification/begin → intent:// URI (GMS 直指)"""
    tail = url.split("://", 1)[1]
    return ("intent://" + tail + "#Intent;scheme=https"
            ";package=com.google.android.gms"
            ";action=android.intent.action.VIEW;end")


async def _resolve_intent_from_shortlink(page, short_url):
    """g.co/verify 短链 → 真实设备流 begin URL（含 plt 令牌）。

    短链 302 到 accounts.google.com/shorturl?ns=1&sc=XXXX，该页是会话
    绑定的 JS 中转页，服务端解析不出目标；必须在同一浏览器会话里打开。
    落地页（设备流）通常带 intent:// anchor 或 URL 本身即 begin 链接。
    """
    log.info(f"[短链] 新标签页解析 {short_url[:60]}")
    tab = await page.context.new_page()
    try:
        await tab.goto(short_url, wait_until="domcontentloaded", timeout=30000)
        for _ in range(10):
            u = tab.url or ""
            if "devicephoneverification" in u:
                log.info(f"[短链] 落地页即设备流: {u[:90]}")
                return _intent_from_https(u)
            anchor = await tab.evaluate(_JS_INTENT_ANCHOR)
            if anchor:
                log.info(f"[短链] 落地页 anchor: {anchor[:90]}")
                return anchor
            # 页面文本里的 begin 链接
            try:
                b = await extract_qr_url(tab)
                if b and "devicephoneverification" in b:
                    log.info(f"[短链] 落地页 QR 解出 begin: {b[:90]}")
                    return _intent_from_https(b)
            except Exception:
                pass
            await tab.wait_for_timeout(2500)
        log.warning(f"[短链] 未能解析出设备流 URL (落地: {tab.url[:80]})")
    except Exception as e:  # noqa: BLE001
        log.warning(f"[短链] 解析失败: {e}")
    finally:
        try:
            await tab.close()
        except Exception:
            pass
    return None


def _fire_gms_intent_via_adb(intent_url):
    """用 ADB 直接在手机上触发 GMS 设备验证。

    背景: vivo/iQOO 自带浏览器会静默丢弃 intent:// 链接（自动跳转和
    手动点击都无效），所以拿手机上已连接的 ADB 直接 am start，
    完全绕开浏览器环节。若 ADB 不可用则返回 False，走原扫码路径。
    """
    import subprocess as sp
    try:
        r = sp.run([ADB_BIN, "devices"], capture_output=True, text=True,
                   encoding="utf-8", errors="replace", timeout=20)
        serials = [l.split("\t")[0] for l in (r.stdout or "").splitlines()[1:]
                   if "\tdevice" in l]
        if not serials:
            log.warning("[ADB] 无已连接设备 — 回退到手机扫码/浏览器路径")
            return False
        # intent:// URI 无法直接经 am -d 触发 (am 不解析 intent scheme,
        # 会报 "unable to resolve Intent")，必须拆成 https URL + 目标包名:
        #   intent://accounts.google.com/...#Intent;scheme=https;
        #   package=com.google.android.gms;action=...VIEW;end
        # → am start -a VIEW -d 'https://accounts.google.com/...' -p com.google.android.gms
        https_url = intent_url
        if intent_url.startswith("intent://"):
            https_url = ("https://" + intent_url[len("intent://"):].split(
                "#Intent;", 1)[0])
        ok = True
        for s in serials:
            # 先唤醒屏幕（锁屏下 GMS 界面不显示，用户会以为"没弹"）
            sp.run([ADB_BIN, "-s", s, "shell",
                    "input keyevent KEYCODE_WAKEUP"],
                   capture_output=True, text=True, encoding="utf-8",
                   errors="replace", timeout=15)
            # URL 含 ? & # 等 shell 特殊字符，用单引号包住；BROWSABLE 类别
            # 模拟浏览器触发，包名直指 GMS
            r2 = sp.run([ADB_BIN, "-s", s, "shell",
                         "am start -a android.intent.action.VIEW"
                         " -c android.intent.category.BROWSABLE"
                         f" -d '{https_url}' -p com.google.android.gms"],
                        capture_output=True, text=True, encoding="utf-8",
                        errors="replace", timeout=30)
            out = ((r2.stdout or "") + (r2.stderr or "")).strip()
            if "Error" in out or "not started" in out:
                ok = False
                log.warning(f"[ADB] intent 触发失败 ({s}): {out[:160]}")
            else:
                log.info(f"[ADB] {s}: {out[:120]}")
        if not ok:
            return False
        log.info(f"[ADB] 已在 {len(serials)} 台设备上直接触发 GMS 设备验证"
                 f"（intent 链接绕过浏览器）")
        try:
            os.makedirs("data", exist_ok=True)
            with open("data/gms_intent_url.txt", "w", encoding="utf-8") as f:
                f.write(intent_url)
        except Exception:
            pass
        return True
    except Exception as e:  # noqa: BLE001
        log.warning(f"[ADB] intent 直接触发失败（回退扫码路径）: {e}")
        return False


def start_gms_server():
    try:
        srv = http.server.ThreadingHTTPServer(("0.0.0.0", GMS_SERVER_PORT),
                                              _GmsHandler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        return True
    except Exception as e:
        log.warning(f"GMS 跳转服务器启动失败: {e}")
        return False


def banner(msg):
    print("\n" + "=" * 66, flush=True)
    print(">>> " + msg, flush=True)
    print("=" * 66, flush=True)


async def page_text(page):
    try:
        return await page.evaluate("() => document.body ? document.body.innerText : ''")
    except Exception:
        return ""


async def page_lower(page):
    return (await page_text(page)).lower()


def pick_name():
    try:
        with open(Config.NAMES_FILE, "r", encoding="utf-8") as f:
            names = [n.strip() for n in f if n.strip()]
        line = random.choice(names)
        parts = line.split()
        if len(parts) >= 2:
            return parts[0], parts[-1]
        return parts[0], "Doe"
    except Exception:
        return random.choice(["James", "Emma", "Lucas"]), random.choice(["Smith", "Brown", "Wilson"])


def make_username(first, last):
    style = random.choice(["dot", "plain"])
    base = f"{first}.{last}" if style == "dot" else f"{first}{last}"
    base = re.sub(r"[^a-z0-9.]", "", base.lower())
    return base + str(random.randint(100, 9999))


def gen_password():
    pool = string.ascii_letters + string.digits
    pw = [
        random.choice(string.ascii_uppercase),
        random.choice(string.ascii_lowercase),
        random.choice(string.digits),
        random.choice("!@#$%&*"),
    ] + [random.choice(pool) for _ in range(10)]
    random.shuffle(pw)
    return "".join(pw)


def normalize_phone(raw):
    digits = re.sub(r"\D", "", raw)
    if len(digits) == 11 and digits.startswith("1"):
        return "+86" + digits          # 中国大陆手机号
    return "+" + digits if not raw.startswith("+") else raw


def save_record(record, path="data/semi_auto_accounts.json"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    records = []
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                records = json.load(f)
        except Exception:
            records = []
    records.append(record)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(records, f, ensure_ascii=False, indent=2)
    log.info(f"账号信息已保存到 {path}")


# ══════════════════════════════════════════════════════════════════════════════
# 主流程
# ══════════════════════════════════════════════════════════════════════════════

async def run(args):
    Config.HEADLESS_MODE = False          # 必须有头，用户要手动输验证码

    first_name, last_name = pick_name()
    username = make_username(first_name, last_name)
    password = Config.YOUR_PASSWORD or gen_password()
    phone = normalize_phone(args.phone)
    b_month, b_day, b_year = (Config.YOUR_BIRTHDAY.split() + ["1", "1", "1990"])[:3]

    if args.manual_scan:
        if start_gms_server():
            lan_ip = _get_lan_ip()
            log.info(f"GMS 跳转服务器已就绪: http://{lan_ip}:{GMS_SERVER_PORT}/gms")

    banner("半自动测试开始 — 请关注浏览器窗口")
    print(f"  姓名   : {first_name} {last_name}")
    print(f"  用户名 : {username}@gmail.com")
    print(f"  密码   : {password}")
    print(f"  手机号 : {phone}")
    print(f"  验证码 : [手动] — 出现提示后请在浏览器窗口输入")

    manager = PlaywrightStealthManager()
    proxy = args.proxy or None
    if not await manager.initialize(proxy=proxy, is_premium=args.mobile):
        log.error("浏览器初始化失败")
        return 1
    page = manager.page
    is_mobile = getattr(manager, "is_mobile", False)
    log.info("浏览器已启动（有头模式）")

    # ── RPC 网络捕获（诊断 crossflow 轮询到底检查什么） ───────────────
    rpc_log = []

    async def _on_response(resp):
        try:
            u = resp.url
            if "batchexecute" not in u:
                return
            req = resp.request
            q = urllib.parse.parse_qs(urllib.parse.urlsplit(u).query)
            try:
                rtext = (await resp.text())[:500]
            except Exception:
                rtext = "<read error>"
            rpc_log.append({
                "t": datetime.now().strftime("%H:%M:%S"),
                "path": u[:150],
                "rpcids": q.get("rpcids", ["?"])[0],
                "f.req": (req.post_data or "")[:400],
                "status": resp.status,
                "resp": rtext,
            })
            log.info(f"[RPC] {q.get('rpcids', ['?'])[0]} -> {resp.status}")
        except Exception:
            pass

    page.on("response", _on_response)

    # 修正窗口尺寸：视口取实际屏幕大小（指纹档位可能比屏幕大）
    # 移动端模拟模式下保留其自带的手机视口（412x915），不要覆盖
    if not args.mobile:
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
    else:
        log.info("移动端模拟模式：保留手机视口")

    # ── Step 0: 轻量预热（可选 —— 住宅代理流量贵，默认关闭） ─────────
    if args.prewarm:
        try:
            log.info("轻量预热：访问 Google 并搜索…")
            await page.goto("https://www.google.com", timeout=25000,
                            wait_until="domcontentloaded")
            await page.wait_for_timeout(random.randint(2000, 4000))
            for btn in ["button:has-text('Accept all')", "button:has-text('I agree')",
                        "#L2AGLb"]:
                try:
                    el = await page.query_selector(btn)
                    if el and await el.is_visible():
                        await el.click()
                        await page.wait_for_timeout(1000)
                        break
                except Exception:
                    pass
            search_box = await page.query_selector("textarea[name='q'], input[name='q']")
            if search_box:
                query = random.choice(["gmail sign up", "create google account",
                                       "best email provider"])
                await search_box.click()
                for ch in query:
                    await page.keyboard.type(ch, delay=random.randint(50, 110))
                await page.keyboard.press("Enter")
                await page.wait_for_timeout(random.randint(3000, 5000))
            log.info("预热完成，进入注册页…")
        except Exception as e:
            log.warning(f"预热（非致命）: {e}")

    try:
        # ── Step 1: 打开注册页 ─────────────────────────────────────────
        signup_urls = [
            "https://accounts.google.com/lifecycle/steps/signup/name?continue=https%3A%2F%2Fmyaccount.google.com%3Futm_source%3Daccount&dsh=S1527412391%3A" + str(random.randint(1000000000, 9999999999)) + "&flowEntry=SignUp&flowName=GlifWebSignIn&hl=en&theme=glif",
            "https://accounts.google.com/signup/v2/createaccount?biz=false&flowName=GlifWebSignIn&flowEntry=SignUp&hl=en",
        ]
        for url in signup_urls:
            try:
                await page.goto(url, timeout=30000, wait_until="domcontentloaded")
                if await page.wait_for_selector("input[name='firstName']", timeout=10000):
                    break
            except Exception:
                continue
        else:
            log.error("无法打开 Google 注册页（检查网络/代理）")
            return 1
        log.info("已打开注册页")

        # ── Step 2: 姓名 ───────────────────────────────────────────────
        await manager.natural_type("input[name='firstName']", first_name)
        await page.wait_for_timeout(400)
        await manager.natural_type("input[name='lastName']", last_name)
        await page.wait_for_timeout(600)
        await _try_click(page, SEND_SELECTORS)
        await page.wait_for_timeout(3000)
        log.info("已填写姓名")

        # ── Step 3: 生日 / 性别 ────────────────────────────────────────
        await manager.fill_birthday_gender(b_month, b_day, b_year, str(Config.YOUR_GENDER))
        await page.wait_for_timeout(600)
        await _try_click(page, SEND_SELECTORS)
        await page.wait_for_timeout(3000)
        log.info("已填写生日/性别")

        # ── Step 4: 用户名（自动重试被占用） ───────────────────────────
        taken_signals = ["that username is taken", "username is taken", "try another"]
        USERNAME_SELECTORS = [
            'input[name="Username"]', 'input[name="username"]',
            'input[aria-label*="username" i]', 'input[aria-label*="Gmail address" i]']
        for attempt in range(4):
            # 等待用户名页出现（慢节点/慢网络时多等一会）
            field = None
            w_deadline = time.time() + 25
            while time.time() < w_deadline:
                field = await _find_input(page, USERNAME_SELECTORS)
                if field:
                    break
                # 可能需要先点 "Create your own" 或最后一个单选
                await _try_click(page, ["text=Create your own"])
                radios = await page.query_selector_all("input[type='radio']")
                if radios:
                    try:
                        await radios[-1].click()
                    except Exception:
                        pass
                await page.wait_for_timeout(1500)
            if not field:
                log.error("找不到用户名输入框")
                return 1
            cur = username if attempt == 0 else username + str(random.randint(10, 99))
            await field.click()
            await field.fill(cur)
            await page.wait_for_timeout(600)
            await _try_click(page, SEND_SELECTORS)
            await page.wait_for_timeout(3000)
            text = (await page_lower(page))
            if any(s in text for s in taken_signals):
                log.warning(f"用户名 {cur} 已被占用，换一个重试")
                continue
            username = cur
            break
        log.info(f"用户名确定: {username}")

        # ── Step 5: 密码 ───────────────────────────────────────────────
        pw = await _find_input(page, ['input[name="Passwd"]', 'input[type="password"]'])
        if pw:
            await pw.click()
            await pw.fill(password)
        pw2 = await _find_input(page, ['input[name="PasswdAgain"]',
                                       'input[name="ConfirmPasswd"]'])
        if pw2:
            await pw2.click()
            await pw2.fill(password)
        await page.wait_for_timeout(600)
        await _try_click(page, SEND_SELECTORS)
        await page.wait_for_timeout(4000)
        log.info("已提交密码，等待验证页…")

        # ── Step 6-10: 统一验证状态机（自适应 QR/手机页/验证码页/出错页/登录收尾） ──
        origin = page                 # 原注册页（crossflow 轮询）
        active = page                 # 当前操作的页面
        sms_tab_open = False
        accepted = False
        last_code, stable_cnt, last_submitted = "", 0, ""
        phone_filled_url = None
        announced = set()
        blank_since_map = {}
        pwd_resubmits = 0
        downgrade_attempts = 0
        last_consent_click = 0.0
        device_check_clicked = None
        sms_api_done = False
        vm_deadline = time.time() + 30 * 60
        last_diag = 0.0

        async def watch_outcome():
            """提交验证码后观察 20 秒: 'accepted' / 'rejected' / 'pending'"""
            deadline = time.time() + 20
            while time.time() < deadline:
                text = (await page_lower(active))
                if any(s in text for s in CODE_ERROR_SIGNALS):
                    return "rejected"
                code_still = (await _find_input(active, CODE_INPUT_SELECTORS)
                              or await active.evaluate(CODE_VALUE_JS))
                if not code_still:
                    return "accepted"
                await asyncio.sleep(1.5)
            return "pending"

        while time.time() < vm_deadline:
            text = (await page_lower(active))
            url = active.url.lower()

            # 硬拦截
            if any(s in text for s in INSECURE_SIGNALS):
                log.error("Google 拦截：'This browser or app may not be secure' "
                          "— 中止本次测试")
                return 1

            # 会话过期 / 风控终止
            if ("session expired" in text or "sessionexpired" in url
                    or "you're not signed in" in text):
                log.error("[状态机] Google 终止了会话（session expired / 风控）— "
                          "该 IP 已被重点盯上，建议更换网络节点后重试")
                break

            # 终审拒绝（IP 被拉黑注册）
            if "could not create your google account" in text \
                    or "/signup/error" in url:
                log.error("[状态机] Google 拒绝创建账号（signup/error/1）— "
                          "该 IP 注册已被拉黑，请更换节点/等待冷却后重试")
                break

            # 成功
            if is_success(text, url):
                log.info("✅ 页面已到达成功/条款状态")
                accepted = True
                break

            # 人机验证（精确区分：挑战框 vs 右下角徽章/不可见组件。
            # 徽章 iframe 在 .grecaptcha-badge 容器内且非交互式，必须排除）
            cap_info = await active.evaluate("""() => {
                const frames = Array.from(document.querySelectorAll(
                    'iframe[src*="recaptcha"], iframe[title*="reCAPTCHA"]'));
                for (const f of frames) {
                    const r = f.getBoundingClientRect();
                    const src = f.src || '';
                    if (f.closest('.grecaptcha-badge')) continue;  // 徽章角标
                    if (src.includes('api2/bframe') && r.width > 200) {
                        return { type: 'challenge', w: r.width, h: r.height };
                    }
                    if (src.includes('api2/anchor') &&
                        r.width > 200 && r.height > 50 && r.height < 250) {
                        return { type: 'anchor', w: r.width, h: r.height };
                    }
                }
                return null;
            }""")
            if cap_info:
                if "captcha" not in announced:
                    banner("检测到人机验证 (reCAPTCHA) — 请在浏览器中手动完成")
                    log.warning(f"[状态机] 可见人机验证 ({cap_info['type']} "
                                f"{cap_info['w']:.0f}x{cap_info['h']:.0f}) — 等待您手动完成")
                    announced.add("captcha")
                await asyncio.sleep(2)
                continue
            announced.discard("captcha")

            # Google 真正的出错页（注意：crossflow 等待页文案里也有
            # "If something went wrong..."，必须用 "sorry" 开头精确匹配）
            if "sorry, something went wrong" in text or "unknownerror" in url:
                if "error" not in announced:
                    banner("Google 出错页 — 脚本自动点击 Next 重试")
                    log.warning("[状态机] 出错页 — 自动点击 Next")
                    announced.add("error")
                await _try_click(active, SEND_SELECTORS)
                await active.wait_for_timeout(2500)
                continue
            announced.discard("error")

            # 页面长时间空白 → 自动刷新一次（可能卡在加载）
            if not text.strip():
                blank_since = blank_since_map.get(url.split("?")[0])
                if blank_since is None:
                    blank_since_map[url.split("?")[0]] = time.time()
                elif time.time() - blank_since > 45:
                    blank_since_map[url.split("?")[0]] = time.time()
                    if "blank_reload" not in announced:
                        log.warning("[状态机] 页面空白超过 45 秒 — 自动刷新")
                        announced.add("blank_reload")
                    try:
                        await active.reload(timeout=20000,
                                            wait_until="domcontentloaded")
                        await active.wait_for_timeout(3000)
                    except Exception:
                        pass
            else:
                blank_since_map.pop(url.split("?")[0], None)

            # ── 验证页判定：移动设备检查 UI / 桌面 QR ─────────────────────
            qrish = (detect_page_type(text) == "qr_code" or "qrcode" in url
                     or "verify some info" in text)
            device_check_ui = ("do a device check" in text
                               or "use this phone" in text)

            if qrish and not sms_tab_open:
                # ── 手动扫码模式：用户真机扫码，脚本等待页面推进后接管 ──
                if args.manual_scan:
                    if "manual_scan" not in announced:
                        announced.add("manual_scan")
                        # ── GMS 原生认证路径 ──
                        # (1) 提取页面上的 intent:// anchor（带重试——
                        #     anchor 可能比首屏文本晚渲染）
                        intent_url = None
                        for _ in range(5):
                            intent_url = await active.evaluate(
                                _JS_INTENT_ANCHOR)
                            if intent_url:
                                break
                            await active.wait_for_timeout(3000)
                        # (2) 无 anchor 且拿到的是 g.co/verify 短链 →
                        #     同会话新标签页解析出真正的 begin URL
                        if not intent_url:
                            try:
                                begin_url = await extract_qr_url(active)
                                if begin_url and begin_url.startswith(
                                        "https://"):
                                    if "g.co/" in begin_url:
                                        intent_url = (
                                            await _resolve_intent_from_shortlink(
                                                active, begin_url))
                                    elif "devicephoneverification" in begin_url:
                                        intent_url = _intent_from_https(
                                            begin_url)
                            except Exception:
                                pass
                        if intent_url:
                            GMS_STATE["intent_url"] = intent_url
                            # ── 优先: ADB 直接触发（绕开 vivo 浏览器不支持 intent://）──
                            adb_fired = _fire_gms_intent_via_adb(intent_url)
                            # 渲染 GMS 扫码二维码覆盖层（作为 ADB 失败时的备用）
                            import qrcode
                            lan_ip = _get_lan_ip()
                            scan_url = (f"http://{lan_ip}:{GMS_SERVER_PORT}"
                                        f"/gms")
                            img = qrcode.make(scan_url)
                            buf = io.BytesIO()
                            img.save(buf, format="PNG")
                            data_url = ("data:image/png;base64,"
                                        + base64.b64encode(
                                            buf.getvalue()).decode())
                            await active.evaluate(
                                """(qr) => {
                                    const old = document.getElementById('gmsscan');
                                    if (old) old.remove();
                                    const d = document.createElement('div');
                                    d.id = 'gmsscan';
                                    d.style.cssText = 'position:fixed;top:0;left:0;'
                                        + 'z-index:999999;background:#fff;padding:12px;'
                                        + 'box-shadow:0 0 12px #000;border-radius:8px;';
                                    const h = document.createElement('h3');
                                    h.style.margin = '4px 0';
                                    h.textContent = '📱 用 Android 手机扫描此码';
                                    const p = document.createElement('p');
                                    p.style.margin = '4px 0';
                                    p.textContent = 'GMS 原生设备认证（无短信）';
                                    const img = document.createElement('img');
                                    img.src = qr;
                                    img.width = 320;
                                    img.height = 320;
                                    d.appendChild(h);
                                    d.appendChild(p);
                                    d.appendChild(img);
                                    document.body.appendChild(d);
                                }""", data_url)
                            banner(f"📱 请用 Android 手机扫描页面上新出现的二维码"
                                   f"（GMS 原生认证，无需短信）\n"
                                   f"    备用: 手机浏览器访问 http://{lan_ip}:{GMS_SERVER_PORT}/gms"
                                   + ("    [ADB] 已直接触发手机端 GMS ✓"
                                      if adb_fired else ""))
                            log.warning("[状态机] GMS 扫码模式 — 等待手机端 GMS 认证完成…"
                                        + ("（ADB 已触发，无需扫码）" if adb_fired else ""))
                        else:
                            banner("请用真实手机扫描页面上的二维码完成验证"
                                   "（页面上的 g.co/verify/ 链接也可以）；"
                                   "验证完成后脚本自动接管")
                            log.warning("[状态机] 等待手机扫码验证…（最长 15 分钟）")
                    await asyncio.sleep(3)
                    continue

                # ── 移动模式：crossflow 页就是本机设备检查 UI（无 QR）──
                if args.mobile:
                    # 优先：提取 Continue 按钮内嵌的 intent:// 设备流 URL
                    # （含 plt 手机侧会话令牌 —— 用新标签页打开即完全模拟手机）
                    intent_url = await active.evaluate("""() => {
                        for (const a of document.querySelectorAll('a[href^="intent://"]')) {
                            const h = a.getAttribute('href') || '';
                            if (h.includes('devicephoneverification/begin')) {
                                const m = h.match(/intent:\\/\\/([^#]+)#/);
                                if (m) return 'https://' + m[1];
                            }
                        }
                        return null;
                    }""")
                    if intent_url:
                        log.info("[状态机] 提取到设备流 begin URL（含 plt 令牌）— "
                                 "以新标签页模拟手机打开")
                        verify_page = await active.context.new_page()
                        try:
                            from core.qr_downgrade import _apply_cdp_ua
                            await _apply_cdp_ua(verify_page, device=True)
                        except Exception as e:
                            log.warning(f"iPhone UA 应用失败（非致命）: {e}")
                        try:
                            await verify_page.goto(intent_url, timeout=30000,
                                                   wait_until="domcontentloaded")
                            await verify_page.wait_for_timeout(5000)
                        except Exception as e:
                            log.warning(f"设备流页面打开失败: {e}")
                        active = verify_page
                        sms_tab_open = True
                        log.info(f"[状态机] 设备流标签页已打开: "
                                 f"{verify_page.url[:80]}")
                        continue
                    # 无 intent 链接时退化为点击 Continue（每 30 秒一次）
                    now_dc = time.time()
                    if (device_check_clicked is None
                            or now_dc - device_check_clicked > 30):
                        device_check_clicked = now_dc
                        log.info(f"[状态机] 设备检查页 — 点击 Continue"
                                 f"（url={url[:75]}）")
                        # 1) 若存在 "Do a device check" 选项卡先选中
                        opt_box = await active.evaluate("""() => {
                            const els = document.querySelectorAll(
                                'button, [role="button"], div, span, li, label');
                            for (const el of els) {
                                const t = (el.innerText || '').trim();
                                if (t.startsWith('Do a device check')) {
                                    const r = el.getBoundingClientRect();
                                    if (r.width > 40 && r.height > 10) {
                                        return { x: r.x, y: r.y,
                                                 w: r.width, h: r.height };
                                    }
                                }
                            }
                            return null;
                        }""")
                        if opt_box:
                            await active.mouse.click(
                                opt_box["x"] + opt_box["w"] / 2,
                                opt_box["y"] + opt_box["h"] / 2)
                            log.info("[状态机] 已选中 'Do a device check' 选项")
                            await active.wait_for_timeout(1200)
                        # 2) 定位 Continue 按钮并点击（mouse + tap 双保险）
                        btn = None
                        try:
                            loc = active.get_by_text("Continue", exact=True)
                            if await loc.count():
                                btn = loc.first
                        except Exception:
                            btn = None
                        if btn is not None:
                            try:
                                await btn.click(timeout=3000)
                                log.info("[状态机] Continue 已点击 (click)")
                            except Exception:
                                try:
                                    await btn.tap(timeout=3000)
                                    log.info("[状态机] Continue 已点击 (tap)")
                                except Exception as e:
                                    log.warning(f"[状态机] Continue 点击失败: {e}")
                        else:
                            log.warning("[状态机] 未找到 Continue 元素")
                        await active.wait_for_timeout(5000)
                        continue
                    # 已点过，等待页面自行跳转
                    await asyncio.sleep(2)
                    continue
                else:
                    # ── 桌面模式：解码 QR 并降级（最多 3 次，带冷却）──────
                    try:
                        qr_probe = await extract_qr_url(active)
                        has_qr = bool(qr_probe)
                    except Exception:
                        has_qr = False
                    if not has_qr:
                        # 桌面 crossflow 等待页（无 QR 可解码）— 等待轮询
                        await asyncio.sleep(3)
                        continue
                    if downgrade_attempts >= 3:
                        log.error("[状态机] QR 降级连续 3 次失败 — 停止重试，"
                                  "请人工接管或更换 IP 后重跑")
                        await asyncio.sleep(120)
                        continue
                    downgrade_attempts += 1
                    log.info(f"检测到 QR 验证 → 两标签页跨设备降级"
                             f"（第 {downgrade_attempts} 次尝试）… url={url[:70]}")
                    log.info(f"[QR页快照] "
                             f"{' | '.join(text.splitlines()[:4])[:150]}")
                    vtab, method = await start_sms_verification(
                        active, spoof_ua=not args.no_ua_spoof, qr_url=qr_probe)
                    if vtab is None:
                        log.error(f"QR 降级失败（{method}）— 30 秒后重试或请手动接管")
                        await asyncio.sleep(30)
                        continue
                    log.info(f"QR 降级成功（{method}）— 手机号/验证码在【新标签页】操作")
                    active = vtab
                    sms_tab_open = True
                    continue

            # 卡在密码页 → 重新填写并提交（最多 4 次）
            if "/signup/password" in url:
                if pwd_resubmits < 4:
                    pw_field = await _find_input(
                        active, ['input[name="Passwd"]', 'input[type="password"]'])
                    if pw_field:
                        cur = await pw_field.evaluate("el => el.value || ''")
                        if not cur.strip():
                            await pw_field.click()
                            await pw_field.fill(password)
                        pw2 = await _find_input(active, [
                            'input[name="PasswdAgain"]', 'input[name="ConfirmPasswd"]',
                            'input[aria-label*="confirm" i]'])
                        if pw2:
                            cur2 = await pw2.evaluate("el => el.value || ''")
                            if not cur2.strip():
                                await pw2.click()
                                await pw2.fill(password)
                        await _try_click(active, SEND_SELECTORS)
                        pwd_resubmits += 1
                        log.info(f"[状态机] 密码页重新提交（第 {pwd_resubmits} 次）")
                        await active.wait_for_timeout(5000)
                        continue
                else:
                    log.error("[状态机] 密码页多次提交无效 — 请人工检查浏览器")
                    await asyncio.sleep(20)
                    continue

            # 登录收尾（email/password；identifier 页可能是 tel 输入框）
            if "/v3/signin" in url:
                inputs_info = await active.evaluate("""() => {
                    const out = [];
                    for (const el of document.querySelectorAll('input')) {
                        const r = el.getBoundingClientRect();
                        if (r.width > 0 && r.height > 0)
                            out.push(el.type + '|' + (el.name || el.id || ''));
                    }
                    return out.slice(0, 6).join(',');
                }""")
                if inputs_info:
                    log.info(f"[登录收尾] 可见输入框: {inputs_info[:100]}")
                id_field = await _find_input(active, [
                    'input[type="email"]', 'input[name="identifier"]',
                    'input[autocomplete="username"]'])
                fill_val = f"{username}@gmail.com"
                if not id_field:
                    id_field = await _find_input(active, ['input[type="tel"]'])
                    if id_field and "phone" in (await page_lower(active)):
                        fill_val = phone
                if id_field:
                    cur = await id_field.evaluate("el => el.value || ''")
                    if not cur.strip():
                        await id_field.click()
                        await id_field.fill(fill_val)
                        await active.wait_for_timeout(600)
                        await _try_click(active, SEND_SELECTORS)
                        log.info(f"[登录收尾] 已填入 {fill_val} 并提交")
                        await active.wait_for_timeout(4000)
                        continue
                pw_field = await _find_input(active, ['input[type="password"]'])
                if pw_field:
                    cur = await pw_field.evaluate("el => el.value || ''")
                    if not cur.strip():
                        await pw_field.click()
                        await pw_field.fill(password)
                        await active.wait_for_timeout(600)
                        await _try_click(active, SEND_SELECTORS)
                        log.info("[登录收尾] 已填入密码并提交")
                        await active.wait_for_timeout(5000)
                        continue

            # 设备流 consent 页 → 自动点击下一步进入手机号输入；
            # 转圈等待页（"this may take a few moments"）不点击，静候其自行
            # 轮询推进（点了会破坏状态）
            if "/devicephoneverification/" in url \
                    and not await _find_input(active, PHONE_INPUT_SELECTORS):
                if "this may take a few moments" in text:
                    if "spinner_wait" not in announced:
                        banner("设备流转圈等待中 — 脚本静候其轮询推进（不点击）")
                        log.warning("[状态机] 设备流 spinner 等待页")
                        announced.add("spinner_wait")
                    # RPC 捕获即时落盘（该分支不经过诊断块）
                    try:
                        os.makedirs("data", exist_ok=True)
                        with open("data/rpc_capture_live.json", "w",
                                  encoding="utf-8") as f:
                            json.dump(rpc_log, f, ensure_ascii=False, indent=2)
                    except Exception:
                        pass
                    await asyncio.sleep(3)
                    continue
                now_c = time.time()
                if now_c - last_consent_click > 8:
                    last_consent_click = now_c
                    log.info("[状态机] 设备流 consent 页 — 自动点击下一步")
                    await _try_click(active, SEND_SELECTORS + [
                        "button:has-text('Continue')",
                        "a:has-text('Continue')",
                        "a:has-text('Next')"])
                    await active.wait_for_timeout(3000)
                continue

            # ── GMS 扫码成功后的注册收尾（统一处理器）──────────────────
            # 恢复邮箱/联系人/确认页/确认邮箱/条款页 → 自动 Skip → Next → I agree
            # 注意: 确认邮箱页(confirm your email)在 confirmation 与条款页之间，
            # 之前没被识别导致需要手动点 Next
            tail_hit = (any(s in text for s in (
                "add recovery email", "add a recovery contact",
                "review your account info", "privacy and terms",
                "terms of service", "confirm your email", "confirm email",
                "确认邮箱"))
                or "/signup/addrecovery" in url
                or "/signup/confirmation" in url
                or "/lifecycle/steps/signup/" in url)
            # 安全阀: crossflow/设备验证页 与 验证码页 绝不能当收尾页点
            # （否则会在设备验证未完成时被 Skip/Next 跳过，破坏会话）
            tail_blocked = (any(s in url for s in (
                "crossflow", "devicephoneverification", "/shorturl"))
                or any(s in text for s in (
                    "verification code", "enter the code", "verify your phone",
                    "验证码", "get a verification code",
                    "do a device check", "verify some info")))
            if tail_hit and not tail_blocked:
                log.info(f"[状态机] 注册收尾: {url[:65]}")
                await _try_click(active, SKIP_SELECTORS + [
                    "button:has-text('I agree')", "button:has-text('同意')",
                    "button:has-text('Next')", "button:has-text('下一步')",
                    "button:has-text('Yes, I\'m in')",
                    "button:has-text('Confirm')",
                    "button[type='submit']",
                ])
                await active.wait_for_timeout(3500)
                continue

            # SMS API 自动验证（5sim 等）—— 检测到手机号页时一次性接管
            if args.sms_api and not sms_api_done:
                phone_page = (await _find_input(active, PHONE_INPUT_SELECTORS)
                              or await _find_input(active, CODE_INPUT_SELECTORS))
                if phone_page:
                    sms_api_done = True
                    log.info("[状态机] 检测到手机验证页 — 使用 SMS API 自动完成…")
                    from core.phone_bypass import _sms_api_verification
                    ok, method = await _sms_api_verification(
                        active, is_mobile=args.mobile)
                    if ok:
                        accepted = True
                        log.info(f"✅ SMS API 验证成功（{method}）")
                        break
                    log.warning(f"SMS API 验证失败（{method}）— 回退到手动模式")
                    continue

            # 验证码输入 / 手机号输入
            val = await active.evaluate(CODE_VALUE_JS)
            digits = re.sub(r"\D", "", val)
            if len(digits) >= 6:
                if digits == last_submitted:
                    stable_cnt = 0            # 已提交过，等待修改
                elif digits == re.sub(r"\D", "", last_code):
                    stable_cnt += 1
                    if stable_cnt >= 2:
                        last_submitted = digits
                        tab = "验证标签页" if sms_tab_open else "主页"
                        banner(f"检测到验证码已输入（{digits}）— 自动提交…")
                        await _try_click(active, VERIFY_SELECTORS)
                        outcome = await watch_outcome()
                        if outcome == "accepted":
                            accepted = True
                            log.info("✅ 验证码通过！")
                            break
                        if outcome == "rejected":
                            log.warning("验证码被拒 — 请修改验证码，改好后我会自动重新提交")
                        continue
                else:
                    stable_cnt = 0
            else:
                # 手机号输入页（验证码页之前）
                phone_field = await _find_input(active, PHONE_INPUT_SELECTORS)
                if phone_field and active.url != phone_filled_url:
                    log.info(f"[手机页] url={active.url[:80]}")
                    cur = await phone_field.evaluate("el => el.value || ''")
                    if not cur.strip():
                        await phone_field.click()
                        await phone_field.fill(phone)
                        await active.wait_for_timeout(800)
                        await _try_click(active, SEND_SELECTORS)
                        phone_filled_url = active.url
                        log.info(f"已填入手机号 {phone} 并发送")
                        await active.wait_for_timeout(8000)
                    else:
                        phone_filled_url = active.url
                        log.info("手机号输入框已有内容（可能您手动填了），不覆盖")
                    # 提交结果诊断（内联错误检测）
                    post_text = (await page_lower(active))
                    for err in ("this phone number cannot be used",
                                "enter a valid phone", "isn't valid",
                                "couldn't find", "something went wrong"):
                        if err in post_text:
                            log.warning(f"[手机页] 提交被拒（{err}）— 页面: "
                                        f"{active.url[:70]}")
                            break
                elif "code" in text and await _find_input(active, CODE_INPUT_SELECTORS):
                    if "code_wait" not in announced:
                        tab = "验证标签页" if sms_tab_open else "主页"
                        banner(f"请在【{tab}】的验证码输入框中输入收到的 6 位短信验证码")
                        announced.add("code_wait")

            # 诊断
            now = time.time()
            if now - last_diag > 20:
                snippet = " | ".join(text.splitlines()[:3])[:110]
                tab = "验证标签页" if sms_tab_open else "主页"
                log.info(f"[状态机/{tab}] url={url[:80]}")
                log.info(f"[状态机/{tab}] 页面: {snippet}")
                last_diag = now
                # RPC 捕获定期落盘（防止中断丢失）
                try:
                    os.makedirs("data", exist_ok=True)
                    with open("data/rpc_capture_live.json", "w",
                              encoding="utf-8") as f:
                        json.dump(rpc_log, f, ensure_ascii=False, indent=2)
                except Exception:
                    pass

            await asyncio.sleep(1.5)
        else:
            log.error("验证阶段超时（30 分钟）")

        if not accepted:
            log.error("验证未完成 — 直接进入账号确认环节")

        # 验证完成后：回到原注册页，等待 crossflow 轮询接续
        if accepted and sms_tab_open:
            log.info("等待原注册页（crossflow 轮询）接续…")
            deadline = time.time() + 150
            while time.time() < deadline:
                text = (await page_lower(origin))
                url = origin.url.lower()
                if is_success(text, url) or "/v3/signin" in url:
                    break
                if any(s in text for s in QR_SIGNALS) or \
                        "crossflowverification" in url:
                    await asyncio.sleep(3)
                    continue
                await asyncio.sleep(1.5)
            text = (await page_lower(origin))
            if (any(s in text for s in QR_SIGNALS)
                    or "crossflowverification" in origin.url.lower()):
                log.info("刷新原注册页以感知验证结果…")
                try:
                    await origin.reload(timeout=30000, wait_until="domcontentloaded")
                    await origin.wait_for_timeout(4000)
                except Exception:
                    pass

        # 登录收尾（若原页进入登录环节 — 用新账号完成注册）
        if accepted:
            for _ in range(6):
                text = (await page_lower(origin))
                url = origin.url.lower()
                if is_success(text, url):
                    break
                if "/v3/signin" not in url:
                    await asyncio.sleep(1.5)
                    continue
                email_field = await _find_input(origin, ['input[type="email"]'])
                if email_field:
                    cur = await email_field.evaluate("el => el.value || ''")
                    if not cur.strip():
                        await email_field.click()
                        await email_field.fill(f"{username}@gmail.com")
                        await origin.wait_for_timeout(600)
                        await _try_click(origin, SEND_SELECTORS)
                        log.info("[登录收尾] 已填入新邮箱并提交")
                        await origin.wait_for_timeout(4000)
                pw_field = await _find_input(origin, ['input[type="password"]'])
                if pw_field:
                    cur = await pw_field.evaluate("el => el.value || ''")
                    if not cur.strip():
                        await pw_field.click()
                        await pw_field.fill(password)
                        await origin.wait_for_timeout(600)
                        await _try_click(origin, SEND_SELECTORS)
                        log.info("[登录收尾] 已填入密码并提交")
                        await origin.wait_for_timeout(5000)
                # 登录过程中若再次出现短信验证挑战 → 等待手动输入
                if await origin.evaluate(CODE_VALUE_JS):
                    banner("登录过程中出现验证码输入框 — 请输入新收到的验证码")
                    lc, st = "", 0
                    w_deadline = time.time() + 10 * 60
                    while time.time() < w_deadline:
                        v = await origin.evaluate(CODE_VALUE_JS)
                        d = re.sub(r"\D", "", v)
                        if len(d) >= 6 and d == re.sub(r"\D", "", lc):
                            st += 1
                            if st >= 2:
                                lc = d
                                break
                        else:
                            st = 0
                        lc = v
                        await asyncio.sleep(0.8)
                    if st >= 2:
                        log.info(f"检测到验证码（{lc}）— 提交…")
                        await _try_click(origin, VERIFY_SELECTORS)
                        await origin.wait_for_timeout(6000)
                await origin.wait_for_timeout(2000)

        # 条款 / 个性化 / 恢复邮箱提示
        deadline = time.time() + 120
        extra_selectors = TERMS_SELECTORS + SKIP_SELECTORS
        for _ in range(8):
            if time.time() > deadline:
                break
            text = (await page_lower(origin))
            if is_success(text, origin.url):
                break
            captcha = await origin.query_selector(
                'iframe[src*="recaptcha"], iframe[title*="reCAPTCHA"]')
            if captcha:
                banner("检测到人机验证 (reCAPTCHA) — 请在浏览器中手动完成")
                cap_deadline = time.time() + 5 * 60
                while time.time() < cap_deadline:
                    if not await origin.query_selector(
                            'iframe[src*="recaptcha"], iframe[title*="reCAPTCHA"]'):
                        break
                    await asyncio.sleep(2)
            clicked = await _try_click(origin, extra_selectors, timeout=2000)
            if not clicked:
                await origin.wait_for_timeout(2000)
            else:
                await origin.wait_for_timeout(2500)

        # ── Step 11: 确认账号创建成功 ──────────────────────────────────
        # 先落盘 RPC 捕获（诊断用）
        try:
            os.makedirs("data", exist_ok=True)
            cap_path = f"data/rpc_capture_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
            with open(cap_path, "w", encoding="utf-8") as f:
                json.dump(rpc_log, f, ensure_ascii=False, indent=2)
            log.info(f"RPC 捕获已保存: {cap_path} ({len(rpc_log)} 条)")
        except Exception as e:
            log.warning(f"RPC 捕获保存失败: {e}")

        account_ok, detail = await _confirm_created(page)
        record = {
            "timestamp": datetime.now().isoformat(),
            "mode": "semi_auto",
            "username": f"{username}@gmail.com",
            "password": password,
            "first_name": first_name,
            "last_name": last_name,
            "phone": phone,
            "created": account_ok,
            "detail": detail,
            "final_url": page.url,
        }
        save_record(record)

        if account_ok:
            banner(f"🎉 测试成功！账号 {username}@gmail.com 已创建")
        else:
            banner(f"⚠️ 未能确认账号创建：{detail}")
        print(f"  用户名: {username}@gmail.com\n  密码  : {password}")
        print(f"  详情  : {detail}")

        if args.keep_open:
            banner("浏览器保持打开（--keep-open），按 Ctrl+C 结束脚本")
            while True:
                await asyncio.sleep(3600)
        else:
            await page.wait_for_timeout(8000)
        return 0 if account_ok else 2

    except KeyboardInterrupt:
        log.warning("用户中断")
        return 130
    finally:
        # 保存浏览器画像（Cookie 状态跨轮复用 → Google 看到老画像）
        try:
            import os as _os
            state_file = getattr(Config, "BROWSER_STATE_FILE",
                                 "data/browser_state.json")
            _os.makedirs(_os.path.dirname(state_file) or ".", exist_ok=True)
            await page.context.storage_state(path=state_file)
            log.info(f"浏览器画像已保存: {state_file}")
        except Exception as e:
            log.warning(f"画像保存失败（非致命）: {e}")
        if not args.keep_open:
            await manager.close()


async def _confirm_created(page):
    """用 myaccount.google.com 的登录态确认账号确实创建成功。"""
    try:
        await page.goto("https://myaccount.google.com/", timeout=20000,
                        wait_until="domcontentloaded")
        await page.wait_for_timeout(4000)
        my_url = page.url.lower()
        my_text = (await page_text(page)).lower()[:600]
        bounced = ("accounts.google.com/signin" in my_url or "servicelogin" in my_url
                   or "sign in" in my_text or "choose an account" in my_text
                   or "use your google account" in my_text)
        if "myaccount.google.com" in my_url and not bounced:
            return True, "myaccount.google.com 已登录"
        return False, f"未登录（跳转到 {my_url[:70]}）"
    except Exception as e:
        return False, f"确认过程出错: {e}"


def main():
    # Windows 管道输出默认 GBK，emoji 会导致 UnicodeEncodeError
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    parser = argparse.ArgumentParser(description="Google 半自动端到端测试")
    parser.add_argument("--phone", default="13503296855",
                        help="手机号（默认 13503296855，自动补 +86）")
    parser.add_argument("--proxy", default=None,
                        help="代理，格式 host:port 或 host:port:user:pass")
    parser.add_argument("--keep-open", action="store_true",
                        help="结束后保持浏览器打开")
    parser.add_argument("--no-ua-spoof", action="store_true",
                        help="降级后不切换 iPad UA（对照实验/UA被拦截时使用）")
    parser.add_argument("--mobile", action="store_true",
                        help="Android 移动端模拟（强制 Google 走短信验证而非 QR）")
    parser.add_argument("--sms-api", action="store_true",
                        help="用 SMS API（5sim/HeroSMS 等）全自动完成手机验证")
    parser.add_argument("--prewarm", action="store_true",
                        help="注册前预热（消耗代理流量，默认关闭）")
    parser.add_argument("--manual-scan", action="store_true",
                        help="QR 出现时等待用户真机扫码，脚本随后接管剩余流程")
    args = parser.parse_args()
    try:
        sys.exit(asyncio.run(run(args)))
    except KeyboardInterrupt:
        sys.exit(130)


if __name__ == "__main__":
    main()
