"""
Offline end-to-end harness for the QR→SMS downgrade flow
(core/qr_downgrade.py — the Python port of google-qr-sms-helper).

Serves a mock of Google's QR challenge + DevicePhoneVerificationUi backend
and runs the real module against it with Playwright chromium and the SMS
provider stubbed out.

Mock endpoints
    /v3/signin/challenge/iap/qrcode   — QR challenge page (image + tokens)
    /devicephoneverification/begin    — page behind the QR (tokens live here)
    /devicephoneverification/consent  — consent page (request UUID)
    /devicephoneverification/_/.../batchexecute — MypxBd / YDtwf RPCs
    /uplevelingstep/selection         — SMS / Voice radio page
    /uplevelingstep/phone             — phone number page
    /uplevelingstep/code              — 6-digit code page
    /success                          — "Welcome to Google" end state

Scenarios
    qrimg      — QR only exists as an image (exercises the QR decoders)
    textqr     — QR URL also present in raw HTML (regex fallback)
    handler    — full handle_verification() integration path

Run:  python tests/test_qr_downgrade.py [qrimg|textqr|handler|all]
"""
import asyncio
import http.server
import io
import json
import logging
import os
import socketserver
import sys
import threading
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")

UUID = "a1b2c3d4-1111-2222-3333-444455556666"
BEGIN_TOKENS = {
    "at": "ATTEST_TOKEN_123",
    "dsh": "DSH_TOKEN_456",
    "tl": "ADG_MockTL-abcdef123",
}
# 服务端状态：模拟 Google 的账号级验证状态
STATE = {"fallback": False, "verified": False}

_QR_CACHE = {}


def _qr_png(url):
    """Render the verification URL as a real QR PNG (so the decoders see it)."""
    png = _QR_CACHE.get(url)
    if png is None:
        import qrcode
        buf = io.BytesIO()
        qrcode.make(url).resize((240, 240)).save(buf, format="PNG")
        png = buf.getvalue()
        _QR_CACHE[url] = png
    return png


def qr_page_url(base, scenario):
    cont = f"{base}/uplevelingstep/selection?TL={BEGIN_TOKENS['tl']}&authuser=0&flowName=GlifWebSignIn"
    return (f"{base}/v3/signin/challenge/iap/qrcode?continue={urllib.parse.quote(cont, safe='')}"
            f"&authuser=0&flowName=GlifWebSignIn")


QR_PAGE_TEMPLATE = """<!doctype html><html><head><title>Verify your account</title></head><body>
<h2>Verify some info before creating your account</h2>
<p>Preventing abuse from computer programs</p>
<p>Use your android phone to scan the QR code</p>
{extra}
<img id="qrimg" src="data:image/png;base64,{qr_b64}" width="240" height="240">
<script>"SNlM0e":"{at}";"Qzxixc":"{dsh}"</script>
<script>key:'ds:0', data:["{tl}"]</script>
</body></html>"""

BEGIN_HTML = """<!doctype html><html><head><title>Device phone verification</title></head><body>
<p>Open your phone to continue</p>
<script>"SNlM0e":"{at}";"Qzxixc":"{dsh}"</script>
<script>key:'ds:0', data:["{tl}"]</script>
</body></html>""".format(**BEGIN_TOKENS)

CONSENT_HTML = """<!doctype html><html><body>
<p>Verify it's you — request {uuid}</p>
<form id="f">
<label><input type="radio" name="opt" value="sms" checked> Text message (SMS)</label><br>
<label><input type="radio" name="opt" value="voice"> Voice call</label><br>
<button id="next" type="submit">Next</button>
</form>
<script>
document.getElementById("f").addEventListener("submit", function(e){
  e.preventDefault();
  window.location.href = "/uplevelingstep/phone";
});
</script>
</body></html>""".replace("{uuid}", UUID)

SELECTION_HTML = """<!doctype html><html><body>
<h2>How would you like to verify?</h2>
<form id="f">
<label><input type="radio" name="opt" value="sms" checked> Text message (SMS)</label><br>
<label><input type="radio" name="opt" value="voice"> Voice call</label><br>
<button id="next" type="submit">Next</button>
</form>
<script>
document.getElementById("f").addEventListener("submit", function(e){
  e.preventDefault();
  var v = document.querySelector("input[name=opt]:checked").value;
  window.location.href = "/uplevelingstep/phone?method=" + v;
});
</script>
</body></html>"""

PHONE_HTML = """<!doctype html><html><body>
<h2>Enter your phone number</h2>
<p>Get a verification code by text message</p>
<form id="f">
<input type="tel" name="phoneNumber" id="phoneNumberId" placeholder="Phone number">
<button id="next" type="submit">Send</button>
<div id="err"></div>
</form>
<script>
document.getElementById("f").addEventListener("submit", function(e){
  e.preventDefault();
  var p = document.getElementById("phoneNumberId").value.replace(/[^0-9]/g, "");
  if(!p){ document.getElementById("err").textContent = "This field is required"; return; }
  if(p === "15550009999"){
    window.location.href = "/uplevelingstep/code";
  } else {
    document.getElementById("err").textContent = "This phone number cannot be used.";
  }
});
</script>
</body></html>"""

CODE_HTML = """<!doctype html><html><body>
<h2>Enter the code</h2>
<p>Enter the 6-digit code Google sent to your phone</p>
<form id="f">
<input type="tel" name="code" id="code" autocomplete="one-time-code">
<button id="verify" type="submit">Verify</button>
<div id="err"></div>
</form>
<script>
document.getElementById("f").addEventListener("submit", function(e){
  e.preventDefault();
  var c = document.getElementById("code").value;
  if(c === "424242"){
    fetch("/mark-verified").then(function(){ window.location.href = "/success"; });
  }
  else { document.getElementById("err").textContent = "That code didn't work"; }
});
</script>
</body></html>"""

SUCCESS_HTML = """<!doctype html><html><body><h1>Welcome to Google</h1>
<p>Choose your settings</p></body></html>"""


class Handler(http.server.BaseHTTPRequestHandler):
    server_version = "MockGoogle/1.0"

    def _send(self, status, body, ctype="text/html; charset=utf-8"):
        data = body if isinstance(body, bytes) else body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        base = f"http://127.0.0.1:{self.server.server_address[1]}"

        if path.startswith("/v3/signin/challenge/iap/qrcode"):
            # 账号级验证完成后，原注册页（轮询）应直接接续到成功页
            if STATE["fallback"] and STATE["verified"]:
                self.send_response(302)
                self.send_header("Location", "/success")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            # "textqr" scenario leaks the begin URL in the HTML (regex path);
            # "qrimg" keeps it only inside the QR pixels (decoder path).
            leak = Handler.scenario != "qrimg"
            begin = (f"{base}/devicephoneverification/begin"
                     f"?dsh={BEGIN_TOKENS['dsh']}&plt=1")
            extra = f'<script>var beginUrl = "{begin}";</script>' if leak else ""
            html = QR_PAGE_TEMPLATE.format(
                at=BEGIN_TOKENS["at"], dsh=BEGIN_TOKENS["dsh"],
                tl=BEGIN_TOKENS["tl"], extra=extra,
                qr_b64=__import__("base64").b64encode(
                    _qr_png(begin)).decode())
            self._send(200, html)
        elif path.startswith("/devicephoneverification/begin"):
            self._send(200, BEGIN_HTML)
        elif path.startswith("/devicephoneverification/consent"):
            self._send(200, CONSENT_HTML)
        elif path.startswith("/uplevelingstep/selection"):
            self._send(200, SELECTION_HTML)
        elif path.startswith("/uplevelingstep/phone"):
            self._send(200, PHONE_HTML)
        elif path.startswith("/uplevelingstep/code"):
            self._send(200, CODE_HTML)
        elif path.startswith("/mark-verified"):
            STATE["verified"] = True
            self._send(200, "ok")
        elif path.startswith("/success"):
            self._send(200, SUCCESS_HTML)
        else:
            self._send(404, "<h1>404</h1>")

    def do_POST(self):
        parsed = urllib.parse.urlsplit(self.path)
        length = int(self.headers.get("Content-Length", 0))
        form = urllib.parse.parse_qs(self.rfile.read(length).decode("utf-8"))
        freq = json.loads(form.get("f.req", ["[]"])[0])
        rpcid = freq[0][0][0] if freq and freq[0] else ""
        ua = self.headers.get("User-Agent", "")

        if "iPad" not in ua and "iPhone" not in ua:
            # DevicePhoneVerificationUi calls run under the iPhone UA and the
            # selection-page requests under the iPad Mini UA (desktop UAs make
            # Google bounce back to the QR page).
            self._send(403, ")]}'\n\n[[]]")
            return

        if rpcid == "MypxBd":
            self._send(200, ")]}'\n\n[[[\"wrb.fr\",\"MypxBd\",null,null,null,\"generic\"]]]")
        elif rpcid == "YDtwf":
            STATE["fallback"] = True
            self._send(200, ")]}'\n\n[[[\"wrb.fr\",\"YDtwf\",\"[3,null,4]\",null,null,null,\"generic\"]]]")
        else:
            self._send(200, ")]}'\n\n[[[\"erh\",\"afht\",0]]]")

    def log_message(self, *args):
        pass


class Server(socketserver.TCPServer):
    allow_reuse_address = True


def start_server():
    httpd = Server(("127.0.0.1", 0), Handler)
    Handler.server = httpd
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    return httpd, httpd.server_address[1]


def stub_sms_manager():
    """Deterministic SMS provider: number +1555 000 9999, code 424242."""
    from services import sms_manager

    async def fake_balance(service_name=None):
        return {"fake": 100.0}

    async def fake_get_phone():
        return {"phone": "15550009999", "id": "999", "service": "fake"}

    async def fake_get_code(service_name, order_id, wait_time=180):
        return "424242"

    async def fake_cancel(service_name, order_id):
        return True

    async def fake_finish(service_name, order_id):
        return True

    sms_manager.check_balance = fake_balance
    sms_manager.get_phone_from_any_service = fake_get_phone
    sms_manager.get_code_from_service = fake_get_code
    sms_manager.cancel_order = fake_cancel
    sms_manager.finish_order = fake_finish


async def run_scenario(name, port):
    from playwright.async_api import async_playwright
    from config.settings import Config

    STATE.update({"fallback": False, "verified": False})   # 每个场景重置
    base = f"http://127.0.0.1:{port}"
    Handler.scenario = name if name in ("qrimg", "textqr") else "textqr"

    stub_sms_manager()
    Config.HEADLESS_MODE = True
    Config.QR_DOWNGRADE_TO_SMS = True
    Config.ABORT_ON_QR = True
    Config.FIVESIM_API_KEY = "test-key"

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        # 页内 fetch 直接使用页面 UA（真实 Google 上由 context.route 按 URL
        # 切换 iPad/iPhone；mock 场景统一用 iPad Mini）
        from core.qr_downgrade import IPAD_MINI_UA
        context = await browser.new_context(user_agent=IPAD_MINI_UA)
        page = await context.new_page()

        if name == "handler":
            # Full integration path through handle_verification()
            from core.phone_bypass import handle_verification
            await page.goto(qr_page_url(base, name), timeout=15000)
            success, method, restart = await handle_verification(
                page, is_mobile=False, use_sms_api=True)
            print(f"[{name}] handle_verification -> success={success} "
                  f"method={method} restart={restart} url={page.url}")
            ok = success and "/success" in page.url
        else:
            from core.qr_downgrade import downgrade_qr_to_sms
            await page.goto(qr_page_url(base, name), timeout=15000)
            success, method = await downgrade_qr_to_sms(
                page, is_mobile=False, use_sms_api=True)
            print(f"[{name}] downgrade_qr_to_sms -> success={success} "
                  f"method={method} url={page.url}")
            ok = success and "/success" in page.url

        await browser.close()
        return ok


async def main():
    which = sys.argv[1] if len(sys.argv) > 1 else "all"
    httpd, port = start_server()

    scenarios = ["qrimg", "textqr", "handler"] if which == "all" else [which]
    results = {}
    try:
        for name in scenarios:
            results[name] = await run_scenario(name, port)
    finally:
        httpd.shutdown()

    print("=" * 60)
    all_ok = True
    for name, ok in results.items():
        print(f"  {name:10s} -> {'PASS' if ok else 'FAIL'}")
        all_ok = all_ok and ok
    print("=" * 60)
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
