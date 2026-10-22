"""
Offline harness for the Yahoo flow.

Serves mock variants of Yahoo's signup form and runs the real
core/yahoo_runner.py state machine against them with HeroSMS stubbed out.

Scenarios
    onepage   - name + address + password + DOB + phone on ONE screen
    stepped   - name/address/password screen -> phone screen -> OTP screen
    existing  - the "Existing email" variant (must be rejected by _open_signup)

Run:  python tests/test_yahoo_flow.py [onepage|stepped|existing|all]
"""
import asyncio
import http.server
import os
import socketserver
import sys
import threading

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

COMMON_HEAD = """<!doctype html><html><body>
<h1>Create a Yahoo account</h1>
<div id="err"></div>"""

ONE_PAGE = COMMON_HEAD + """
<form id="f" onsubmit="return step1(event)">
  <input id="reg-firstName" name="firstName" placeholder="First name">
  <input id="reg-lastName" name="lastName" placeholder="Last name">
  <input id="reg-email" name="email" placeholder="New Yahoo email">
  <span>@yahoo.com</span>
  <input id="reg-passwd" name="passwd" type="password" placeholder="Password">
  <select name="month"><option value="">Month</option>
    <option value="1">January</option><option value="2">February</option>
    <option value="3">March</option><option value="4">April</option>
    <option value="5">May</option><option value="6">June</option>
    <option value="7">July</option><option value="8">August</option>
    <option value="9">September</option><option value="10">October</option>
    <option value="11">November</option><option value="12">December</option></select>
  <input name="day" placeholder="Day">
  <input name="year" placeholder="Year">
  <select name="country"><option value="1">United States (+1)</option>
    <option value="44">United Kingdom (+44)</option></select>
  <input name="phone" type="tel" placeholder="Phone number">
  <button name="signup" type="submit">Next</button>
</form>
<div id="step2" style="display:none">
  <p>Enter the code sent to your phone</p>
  <input name="code" autocomplete="one-time-code">
  <button id="verify" type="button">Verify</button>
</div>
<script>
function step1(e){
  e.preventDefault();
  var email = document.querySelector("#reg-email").value;
  var phone = document.querySelector("input[name=phone]").value;
  var err = document.getElementById("err");
  if(!email){ err.textContent = "This field is required"; return false; }
  if(!phone){ err.textContent = "Phone number is required"; return false; }
  err.textContent = "";
  document.getElementById("f").style.display = "none";
  document.getElementById("step2").style.display = "block";
  return false;
}
document.getElementById("verify").addEventListener("click", function(){
  var code = document.querySelector("input[name=code]").value;
  if(code !== "424242"){
    document.getElementById("err").textContent = "That code is invalid";
    return;
  }
  window.location.href = "/mail";
});
</script>
</body></html>"""

STEPPED = COMMON_HEAD + """
<form id="s1" onsubmit="return go1(event)">
  <input id="reg-firstName" name="firstName" placeholder="First name">
  <input id="reg-lastName" name="lastName" placeholder="Last name">
  <input id="reg-email" name="email" placeholder="New Yahoo email">
  <input id="reg-passwd" name="passwd" type="password" placeholder="Password">
  <select name="month"><option value="">Month</option>
    <option value="1">January</option><option value="2">February</option>
    <option value="3">March</option><option value="4">April</option>
    <option value="5">May</option><option value="6">June</option>
    <option value="7">July</option><option value="8">August</option>
    <option value="9">September</option><option value="10">October</option>
    <option value="11">November</option><option value="12">December</option></select>
  <input name="day" placeholder="Day">
  <input name="year" placeholder="Year">
  <button name="signup" type="submit">Next</button>
</form>
<form id="s2" style="display:none" onsubmit="return go2(event)">
  <p>Enter your phone number</p>
  <select name="country"><option value="1">United States (+1)</option>
    <option value="44">United Kingdom (+44)</option></select>
  <input name="phone" type="tel" placeholder="Phone number">
  <button type="submit">Send code</button>
</form>
<div id="s3" style="display:none">
  <p>Enter the code sent to your phone</p>
  <input name="code" autocomplete="one-time-code">
  <button id="verify" type="button">Verify</button>
</div>
<script>
function go1(e){
  e.preventDefault();
  var email = document.querySelector("#reg-email").value;
  var err = document.getElementById("err");
  if(!email){ err.textContent = "This field is required"; return false; }
  document.getElementById("s1").style.display = "none";
  document.getElementById("s2").style.display = "block";
  return false;
}
function go2(e){
  e.preventDefault();
  var phone = document.querySelector("input[name=phone]").value;
  var err = document.getElementById("err");
  if(!phone){ err.textContent = "Phone number is required"; return false; }
  document.getElementById("s2").style.display = "none";
  document.getElementById("s3").style.display = "block";
  return false;
}
document.getElementById("verify").addEventListener("click", function(){
  var code = document.querySelector("input[name=code]").value;
  if(code !== "424242"){
    document.getElementById("err").textContent = "That code is invalid";
    return;
  }
  window.location.href = "/mail";
});
</script>
</body></html>"""

EXISTING = COMMON_HEAD + """
<form id="f" onsubmit="return false">
  <input id="reg-email" name="email" placeholder="Existing email">
  <input id="reg-firstName" name="firstName" placeholder="First name">
  <input id="reg-lastName" name="lastName" placeholder="Last name">
  <input id="reg-birthYear" name="birthYear" type="tel" maxlength="4" placeholder="Birth year (YYYY)">
  <button name="signup" type="submit">Next</button>
</form>
</body></html>"""

MAIL_HTML = """<!doctype html><html><body>
<h1>Yahoo Mail</h1><p id="mailbox">Inbox</p>
</body></html>"""


class Handler(http.server.BaseHTTPRequestHandler):
    scenario = "onepage"

    def do_GET(self):
        path = self.path.split("?")[0]
        if path.startswith("/mail"):
            body = MAIL_HTML
        elif path.startswith("/existing"):
            body = EXISTING
        else:
            body = {"onepage": ONE_PAGE, "stepped": STEPPED}[Handler.scenario]
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body.encode("utf-8"))

    def log_message(self, *args):
        pass


def start_server():
    httpd = socketserver.TCPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    return httpd, httpd.server_address[1]


def stub_hero_sms():
    """Replace the HeroSMS calls with a deterministic stub."""
    from services import hero_sms

    async def fake_get_number(service=None, country=None, operator=None, max_price=None):
        return {"phone": "15551234567", "id": "1234567"}

    async def fake_wait_for_code(order_id, wait_time=180, interval=5):
        return "424242"

    async def fake_complete(order_id):
        return True

    async def fake_cancel(order_id):
        return True

    hero_sms.get_number = fake_get_number
    hero_sms.wait_for_code = fake_wait_for_code
    hero_sms.complete = fake_complete
    hero_sms.cancel = fake_cancel


async def run_scenario(name, port):
    from config.yahoo import YahooConfig
    base = f"http://127.0.0.1:{port}"

    Handler.scenario = name if name in ("onepage", "stepped") else "onepage"

    if name == "existing":
        # The "Existing email" variant must be skipped: it creates a linked
        # account, not a @yahoo.com address. The runner should fall through
        # to the next URL in the list.
        YahooConfig.SIGNUP_URLS = [
            f"{base}/existing",
            f"{base}/account/create",
        ]
    else:
        YahooConfig.SIGNUP_URLS = [f"{base}/account/create"]

    YahooConfig.MAIL_URL = f"{base}/mail"

    stub_hero_sms()

    from config.settings import Config
    Config.YAHOO_PREWARM = False
    Config.HEADLESS_MODE = True
    Config.HERO_SMS_API_KEY = "test-key"
    Config.HERO_SMS_SERVICE = "mb"

    from core import yahoo_runner

    original_confirm = yahoo_runner._confirm_account

    async def confirm(dom):
        ok, detail = await original_confirm(dom)
        if not ok:
            url = await dom.url()
            if "/mail" in url:
                return True, "mock mailbox"
        return ok, detail

    yahoo_runner._confirm_account = confirm

    ok, reason = await yahoo_runner.async_yahoo_flow(
        0, 1, "john.doe4821", "John", "Doe", "Str0ng!Passw0rd",
        None, None, None,
        month="4", day="12", year="1990",
        use_sms_api=True, domain="yahoo.com")

    print(f"[{name}] RESULT: success={ok} reason={reason}")
    return ok


async def main():
    which = sys.argv[1] if len(sys.argv) > 1 else "all"
    httpd, port = start_server()

    scenarios = ["onepage", "stepped", "existing"] if which == "all" else [which]
    results = {}
    for name in scenarios:
        results[name] = await run_scenario(name, port)

    httpd.shutdown()
    print("=" * 60)
    for name, ok in results.items():
        print(f"  {name:10s} -> {'PASS' if ok else 'FAIL'}")
    print("=" * 60)
    return 0 if all(results.values()) else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
