"""
QR Downgrade - Python port of the `google-qr-sms-helper` Chrome extension.

Google sometimes forces a cross-device QR verification (MO-SMS / GMS
Constellation) that can only be completed by scanning with a real phone.
The extension downgrades it back to the classic "enter phone number ->
receive 6-digit SMS code" flow by:

  1. Decoding the QR code shown on the challenge page (native
     BarcodeDetector in the extension; here via in-page BarcodeDetector
     or a Python zxing-cpp fallback on an element screenshot).
  2. Opening the `devicephoneverification/begin` URL behind the QR and
     extracting the page tokens (SNlM0e = at, Qzxixc = dsh, TL).
  3. POSTing the MypxBd RPC (consent to start device-phone verification),
     fetching the consent page to obtain the request UUID and posting the
     YDtwf RPC with `[null, uuid, dsh, 7, null, tl, false]` which returns
     the non-Android fallback state `[3, null, 4]`.
  4. Redirecting to `uplevelingstep/selection?...&idv_xdevice=1` with an
     iPad Mini User-Agent so Google renders the SMS / Voice radio page
     instead of bouncing back to the QR code.
  5. Selecting the "Text message" option so the regular phone-input page
     appears, then handing over to the existing SMS API verification flow
     (core/phone_bypass._sms_api_verification).

Reference: ../google-qr-sms-helper (background.js / content.js / ua_spoof.js)
"""
import asyncio
import json
import logging
import random
import re
from urllib.parse import quote, urlencode, urlsplit, urlunsplit, parse_qs, unquote

from config.settings import Config

logger = logging.getLogger('gmail_creator_qr_downgrade')

# ── Device profiles (1:1 from the extension's background.js / ua_spoof.js) ──
IPAD_MINI_UA = ("Mozilla/5.0 (iPad; CPU OS 16_6 like Mac OS X) "
                "AppleWebKit/605.1.15 (KHTML, like Gecko) "
                "Version/16.6 Mobile/15E148 Safari/604.1")
IPHONE_UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) "
             "AppleWebKit/605.1.15 (KHTML, like Gecko) "
             "Version/17.5 Mobile/15E148 Safari/604.1")

# Headers the extension strips via declarativeNetRequest rule 1.
_SEC_CH_HEADERS = [
    "sec-ch-ua", "sec-ch-ua-mobile", "sec-ch-ua-platform",
    "sec-ch-ua-platform-version", "sec-ch-ua-model",
    "sec-ch-ua-full-version-list", "sec-ch-ua-arch", "sec-ch-ua-bitness",
]

# ua_spoof.js — main-world navigator alignment (iPad Mini).
# window.innerWidth/innerHeight are intentionally NOT touched, same as the
# extension, to avoid Google's Closure layout redraw resetting the page.
_NAVIGATOR_SPOOF_JS = """(() => {
  const IPAD_MINI_UA = "Mozilla/5.0 (iPad; CPU OS 16_6 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.6 Mobile/15E148 Safari/604.1";
  const define = (prop, value) => {
    try { Object.defineProperty(navigator, prop, { get: () => value, configurable: true }); } catch (e) {}
  };
  define('userAgent', IPAD_MINI_UA);
  define('appVersion', IPAD_MINI_UA.slice(8));
  define('platform', 'iPad');
  define('vendor', 'Apple Computer, Inc.');
  define('maxTouchPoints', 5);
  define('userAgentData', undefined);
})();"""

_QR_DETECT_JS = """
async () => {
  if (!('BarcodeDetector' in window)) return null;
  const detector = new BarcodeDetector({ formats: ['qr_code'] });
  const mediaEls = Array.from(document.querySelectorAll('img, canvas'));
  for (const el of mediaEls) {
    try {
      if (el.clientWidth > 80 && el.clientHeight > 80) {
        const c = document.createElement('canvas');
        c.width = el.naturalWidth || el.clientWidth || 300;
        c.height = el.naturalHeight || el.clientHeight || 300;
        const ctx = c.getContext('2d');
        ctx.fillStyle = '#fff';
        ctx.fillRect(0, 0, c.width, c.height);
        ctx.drawImage(el, 0, 0, c.width, c.height);
        const codes = await detector.detect(c);
        if (codes && codes.length > 0 && codes[0].rawValue) {
          return codes[0].rawValue;
        }
      }
    } catch (e) {}
  }
  return null;
}
"""

_SMS_OPTION_TEXT_SELECTORS = [
    "div[role='radio']:has-text('Text message')",
    "li:has-text('Text message')",
    "label:has-text('Text message')",
    "span:has-text('Text message')",
    "div:has-text('Get a verification code by text')",
    "button:has-text('Text message')",
]

NEXT_SELECTORS = [
    "button:has-text('Next')", "button:has-text('التالي')",
    "button:has-text('Send')", "button[type='submit']",
]

# crossflow 变体页的“等待手机端完成验证”特征
WAITING_SIGNALS = [
    "waiting for verification", "couldn't complete the steps",
    "scan the qr code again", "this may take a few moments",
]


async def select_sms_option(page, timeout=15000):
    """On the verification-method page check the Text message option and submit."""
    try:
        await page.wait_for_load_state("domcontentloaded", timeout=timeout)
    except Exception:
        pass

    radios = page.locator("input[type='radio']")
    count = await radios.count()
    clicked = False

    if count:
        # Prefer the radio whose label mentions SMS / text
        chosen = 0
        for i in range(count):
            try:
                label_txt = (await radios.nth(i).evaluate(
                    "el => (el.closest('label,div,li')||document.body).innerText"
                )) or ""
                if re.search(r"text\s*message|\u77ed\u4fe1|sms", label_txt, re.I):
                    chosen = i
                    break
            except Exception:
                continue

        try:
            await radios.nth(chosen).check(timeout=5000)
            clicked = True
        except Exception:
            try:
                await radios.nth(chosen).click(timeout=5000)
                clicked = True
            except Exception:
                pass
    else:
        # 变体页（crossflowverification 等）用卡片/按钮而不是 radio
        for sel in _SMS_OPTION_TEXT_SELECTORS:
            try:
                loc = page.locator(sel).first
                if await loc.count() and await loc.is_visible():
                    await loc.click(timeout=3000)
                    clicked = True
                    break
            except Exception:
                continue

    if clicked:
        logger.info("QR downgrade: selected the Text message option")
        await page.wait_for_timeout(random.randint(600, 1200))
        for sel in NEXT_SELECTORS:
            try:
                btn = page.locator(sel).first
                if await btn.count() and await btn.is_visible():
                    await btn.click(timeout=3000)
                    break
            except Exception:
                continue
        return True

    logger.warning("QR downgrade: no Text-message option found on the page")
    return False


# ══════════════════════════════════════════════════════════════════════════════
#  Environment spoofing (extension: declarativeNetRequest + ua_spoof.js)
# ══════════════════════════════════════════════════════════════════════════════

async def _installed_route(context):
    """Extension rule 2 replica: iPhone UA for background
    devicephoneverification/* calls.

    NOTE: no blanket accounts.google.com override — route.continue_() can
    override headers but CANNOT REMOVE them (CDP merges), so it would clobber
    the consistent Client-Hints that the CDP setUserAgentOverride generates
    (iPad UA + Windows "sec-ch-ua: Chromium" mismatch = Google's
    "This browser or app may not be secure" block page)."""
    if getattr(context, "_qr_downgrade_route_installed", False):
        return

    async def _handler(route):
        try:
            headers = dict(route.request.headers)
            headers["user-agent"] = Config.QR_DOWNGRADE_DEVICE_UA
            await route.continue_(headers=headers)
        except Exception:
            try:
                await route.continue_()
            except Exception:
                pass

    await context.route("**://accounts.google.com/devicephoneverification/**", _handler)
    await context.add_init_script(_NAVIGATOR_SPOOF_JS)
    context._qr_downgrade_route_installed = True
    logger.info("QR downgrade: device-verification iPhone UA route installed")


async def _apply_cdp_ua(page, device=False):
    """Align Chromium's generated Client Hints with the spoofed UA.
    device=False → iPad Mini (desktop tab); device=True → iPhone (the
    emulated "phone" that completes the device phone verification)."""
    try:
        if device:
            ua = Config.QR_DOWNGRADE_DEVICE_UA
            platform, model, version = "iPhone", "iPhone", "17.5"
        else:
            ua = Config.QR_DOWNGRADE_UA
            platform, model, version = "iPad", "iPad mini", "16.6"
        cdp = await page.context.new_cdp_session(page)
        await cdp.send("Network.setUserAgentOverride", {
            "userAgent": ua,
            "platform": platform,
            "userAgentMetadata": {
                "brands": [],
                "fullVersionList": [],
                "fullVersion": version,
                "platform": platform,
                "platformVersion": f"{version}.0",
                "architecture": "",
                "model": model,
                "mobile": True,
                "bitness": "",
                "wow64": False,
            },
        })
    except Exception as e:
        logger.debug(f"QR downgrade: CDP UA override unavailable: {e}")


# ══════════════════════════════════════════════════════════════════════════════
#  Step 1 — QR extraction (content.js extractQrUrlFromPage)
# ══════════════════════════════════════════════════════════════════════════════

async def extract_qr_url(page):
    """Extract the verification URL encoded in the QR shown on the page.

    Order mirrors content.js: in-page BarcodeDetector → g.co short link in
    the visible text → devicephoneverification/begin URL in the raw HTML.
    An extra Python-side zxing-cpp fallback covers Chromium builds without
    BarcodeDetector (e.g. some headless shells).
    """
    # (a) native BarcodeDetector inside the page
    try:
        value = await page.evaluate(_QR_DETECT_JS)
        if value:
            logger.info(f"QR downgrade: decoded QR via in-page BarcodeDetector")
            return value
    except Exception as e:
        logger.debug(f"QR downgrade: BarcodeDetector unavailable: {e}")

    # (b) short link in page text
    body_text = await page.evaluate("() => document.body ? document.body.innerText : ''")
    m = re.search(r"g\.co/verify/[A-Za-z0-9_-]+", body_text or "")
    if m:
        logger.info("QR downgrade: found g.co/verify short link in page text")
        return "https://" + m.group(0)

    # (c) begin URL inside raw HTML (any host — real Google serves it from
    #     accounts.google.com; the mock server serves it from localhost)
    html = await page.content()
    m = re.search(r"https://[^\s\"'<>]*?/devicephoneverification/begin\?[^\"'\s<>]+", html)
    if m:
        url = m.group(0).replace("\\u003d", "=").replace("\\u0026", "&")
        logger.info("QR downgrade: found devicephoneverification/begin URL in HTML")
        return url

    # (d) Python fallback: screenshot the largest img/canvas and zxing-decode
    value = await _zxing_decode_qr_element(page)
    if value:
        logger.info("QR downgrade: decoded QR via zxing-cpp element screenshot")
        return value

    raise RuntimeError("未能在当前页面识别到二维码，请确认二维码图片已加载 "
                       "(no QR found on the challenge page)")


async def _zxing_decode_qr_element(page):
    try:
        import zxingcpp  # optional dependency
        from PIL import Image
    except ImportError:
        return None

    handle = await page.evaluate("""() => {
        let best = null;
        for (const el of document.querySelectorAll('img, canvas')) {
            if (el.clientWidth > 80 && el.clientHeight > 80) {
                if (!best || el.clientWidth * el.clientHeight > best.w * best.h) {
                    best = { x: el.clientWidth, y: el.clientHeight, i: Array.prototype.indexOf.call(document.querySelectorAll('img, canvas'), el) };
                }
            }
        }
        return best;
    }""")
    if not handle:
        return None
    try:
        el = (await page.query_selector_all("img, canvas"))[handle["i"]]
        img_bytes = await el.screenshot()
        image = Image.open(__import__("io").BytesIO(img_bytes)).convert("L")
        # upscale small renders — helps the decoder
        if image.width < 400:
            image = image.resize((image.width * 3, image.height * 3))
        results = zxingcpp.read_barcodes(image)
        for r in results:
            if r.text:
                return r.text
    except Exception as e:
        logger.debug(f"QR downgrade: zxing decode failed: {e}")
    return None


# ══════════════════════════════════════════════════════════════════════════════
#  Step 2 — Token extraction + RPC injection (background.js handleDowngrade)
# ══════════════════════════════════════════════════════════════════════════════

async def _page_fetch_text(page, url, method="GET", form=None, timeout_ms=45000):
    """Issue the request FROM INSIDE THE PAGE (browser network stack).

    This mirrors the extension's background service worker fetch(): it uses
    the same network path the browser already has (system proxy / VPN),
    automatically carries session cookies and keeps the request on the
    accounts.google.com origin (no CORS). The per-URL User-Agent comes from
    the context route handler (iPad Mini generally, iPhone for
    devicephoneverification/*), exactly like the extension's DNR rules.
    """
    return await page.evaluate("""async ({url, method, form, timeoutMs}) => {
        const init = {
            method,
            credentials: 'include',
            headers: { 'accept-language': 'en-US,en;q=0.9' },
        };
        if (form) {
            init.headers['content-type'] =
                'application/x-www-form-urlencoded;charset=UTF-8';
            init.body = new URLSearchParams(form).toString();
        }
        const ctrl = new AbortController();
        const timer = setTimeout(() => ctrl.abort(), timeoutMs);
        try {
            const r = await fetch(url, { ...init, signal: ctrl.signal });
            return await r.text();
        } finally {
            clearTimeout(timer);
        }
    }""", {"url": url, "method": method, "form": form, "timeoutMs": timeout_ms})


async def _resolve_short_link(context, short_url):
    """Resolve g.co/verify/... links by NAVIGATING a helper tab in the same
    browser context (shared cookies + same network path as the page)."""
    tmp = await context.new_page()
    try:
        await tmp.goto(short_url, timeout=45000, wait_until="domcontentloaded")
        final_url = tmp.url
        if "/devicephoneverification/begin?" in final_url:
            return final_url.split("#")[0]
        html = await tmp.content()
        m = re.search(r"https://[^\s\"'<>]*?/devicephoneverification/begin\?[^\"'\s<>]+", html)
        if m:
            return m.group(0).replace("\\u003d", "=").replace("\\u0026", "&")
        m = re.search(r"devicephoneverification/begin\?[^\"'\s<>]+", html)
        if m:
            return "https://accounts.google.com/" + m.group(0).replace(
                "\\u003d", "=").replace("\\u0026", "&")
        raise RuntimeError(f"短链解析后未找到 begin URL（落地页: {final_url[:90]}）")
    finally:
        await tmp.close()


async def _get_text(page, url):
    return await _page_fetch_text(page, url)


async def _post_rpc(page, origin, rpcid, payload, source_path, at, tl):
    """POST one batchexecute RPC against the DevicePhoneVerificationUi."""
    url = (f"{origin}/devicephoneverification/_/DevicePhoneVerificationUi/data/batchexecute"
           f"?rpcids={rpcid}&source-path={source_path}&hl=en&tl={quote(tl, safe='')}&rt=c")
    freq = json.dumps([[[rpcid, json.dumps(payload), None, "generic"]]])
    return await _page_fetch_text(page, url, method="POST",
                                  form={"f.req": freq, "at": at})


def _extract_tokens(html):
    at_m = re.search(r'"SNlM0e":"([^"]+)"', html)
    dsh_m = re.search(r'"Qzxixc":"([^"]+)"', html)
    tl = ""
    ds0 = re.search(r"key:\s*['\"]ds:0['\"][^}]*data:\[\"([^\"]+)\"\]", html)
    if ds0:
        tl = ds0.group(1)
    else:
        tl_m = re.search(r"ADG-[A-Za-z0-9_-]+", html)
        if tl_m:
            tl = tl_m.group(0)
    return (at_m.group(1) if at_m else None,
            dsh_m.group(1) if dsh_m else None,
            tl)


async def inject_fallback_state(page, qr_url):
    """Run MypxBd → consent → YDtwf. Returns (rid, yd_resp) or raises."""
    target_url = qr_url

    # Resolve g.co/verify short links first — via a helper tab inside the
    # same browser context so it uses the browser's own network path.
    if "g.co/verify/" in target_url:
        target_url = await _resolve_short_link(page.context, target_url)
        logger.info("QR downgrade: short link resolved → "
                    f"{target_url[:80]}...")

    html = await _get_text(page, target_url)
    at, dsh, tl = _extract_tokens(html)
    if not at or not dsh or not tl:
        raise RuntimeError("未能从二维码页面提取出 SNlM0e / Qzxixc / TL 参数 "
                           "(missing page tokens)")
    logger.info("QR downgrade: extracted page tokens (at/dsh/TL)")

    origin = urlsplit(target_url)._replace(path="", query="", fragment="").geturl()

    await _post_rpc(page, origin, "MypxBd",
                    [tl, dsh, False, None, None, False, None, None, "browser"],
                    "%2Fdevicephoneverification%2Finitiate", at, tl)

    consent_url = (f"{origin}/devicephoneverification/consent?flow=browser&plt"
                   f"&dsh={quote(dsh, safe='')}&hl=en&tl={quote(tl, safe='')}")
    consent_html = await _get_text(page, consent_url)
    rid_m = re.search(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
                      consent_html)
    if not rid_m:
        raise RuntimeError("未能从 consent 页面提取到 UUID (no request UUID)")
    rid = rid_m.group(0)

    yd_resp = await _post_rpc(page, origin, "YDtwf",
                              [None, rid, dsh, 7, None, tl, False],
                              "%2Fdevicephoneverification%2Fmodacintro", at, tl)
    return rid, yd_resp, tl, target_url, consent_url


# ══════════════════════════════════════════════════════════════════════════════
#  Step 3 — Redirect to the selection page (content.js runDowngrade)
# ══════════════════════════════════════════════════════════════════════════════

def build_selection_url(qr_page_url):
    """Mirror of content.js: reuse the `continue` parameter when it already
    points at uplevelingstep, otherwise replace /qrcode with /challenge/iap
    and append idv_xdevice=1."""
    split = urlsplit(qr_page_url)
    cont = (parse_qs(split.query).get("continue") or [""])[0]

    if cont and "/uplevelingstep/" in unquote(cont):
        cont = re.sub(r"&idv_xdevice=[^&]*", "", cont)
        cont = re.sub(r"([?&])authuser(&|$)", r"\1authuser=0\2", cont)
        return cont + "&idv_xdevice=1"

    target = qr_page_url.replace("/challenge/iap/qrcode", "/challenge/iap")
    target = re.sub(r"&idv_xdevice=[^&]*", "", target) + "&idv_xdevice=1"
    return target


# ══════════════════════════════════════════════════════════════════════════════
#  Step 4 — Pick "Text message" so the phone-input page renders
#  (select_sms_option is defined near the top, after NEXT_SELECTORS)
# ══════════════════════════════════════════════════════════════════════════════

# ══════════════════════════════════════════════════════════════════════════════
#  Orchestrator
# ══════════════════════════════════════════════════════════════════════════════

def build_device_uplevel_url(tl, origin="https://accounts.google.com"):
    """Selection page URL bound to the DEVICE-verification flow's TL.
    (The extension relies on the QR page's own continue URL when it already
    points at uplevelingstep with the same TL; for the signup crossflow
    variant the TLs differ, so we bind the device flow TL explicitly.)"""
    return (f"{origin}/uplevelingstep/selection?TL={quote(tl, safe='')}"
            f"&authuser=0&flowName=GlifWebSignIn&hl=en&sarp=1&scc=1"
            f"&idv_xdevice=1")


async def start_sms_verification(page, spoof_ua=True, qr_url=None):
    """
    Two-tab "cross device" mode (mirrors how Google designed the flow):

      Tab A (page, untouched): the signup crossflow page keeps polling for
      the device-verification result.

      Tab B (returned): emulates the phone — opens the upleveling selection
      page bound to the DEVICE flow TL with idv_xdevice=1, where the SMS
      option / phone input is offered. The caller completes phone+code here.

    Returns (verify_page, method) — verify_page is None on failure.
    """
    try:
        if spoof_ua:
            logger.info("QR downgrade: preparing iPad-Mini environment...")
            await _installed_route(page.context)

        qr_url = qr_url or await extract_qr_url(page)
        logger.info(f"QR downgrade: QR decoded → {qr_url[:80]}...")

        rid, yd_resp, tl, resolved_url, consent_url = await inject_fallback_state(
            page, qr_url)
        if "[3,null,4]" not in yd_resp.replace(" ", ""):
            logger.warning(f"QR downgrade: server did not accept fallback "
                           f"state: {yd_resp[:120]}")
            return None, "qr_downgrade_rejected"
        logger.info(f"QR downgrade: [3,null,4] locked (rid={rid})")

        # ── 首选路径：crossflow 注册流的原页面自己轮询感知回退状态 ──
        # （upleveling/selection 在注册流上下文里会重定向到登录页，死路；
        #   正确做法是让 crossflow 页的轮询 RPC 拿到 [3,null,4] 后自行
        #   渲染短信选项）
        page_url_l = page.url.lower()
        if ("crossflowverification" in page_url_l
                or "lifecycle/steps/signup" in page_url_l):
            for round_i in range(3):
                try:
                    await page.reload(timeout=30000, wait_until="domcontentloaded")
                except Exception:
                    pass
                await page.wait_for_timeout(random.randint(7000, 10000))
                body = ((await page.evaluate(
                    "() => document.body ? document.body.innerText : ''")
                ) or "").lower()
                url_l = page.url.lower()
                logger.info(f"QR downgrade: crossflow poll round {round_i + 1} "
                            f"→ {url_l[:70]}")
                if "qrcode" in url_l or "scan the qr" in body:
                    continue          # 又弹二维码，继续等轮询生效
                radios = await page.locator("input[type='radio']").count()
                if radios > 0 or "text message" in body \
                        or "get a verification code" in body:
                    logger.info("QR downgrade: crossflow page now offers the "
                                "SMS option — continuing on the origin page")
                    await select_sms_option(page)
                    return page, "sms_selected_on_origin"
            logger.warning("QR downgrade: crossflow page kept waiting — "
                           "falling back to the device verify tab")

        # ── 兜底路径：模拟“手机”直接打开设备验证流的 consent 页 ──
        # （upleveling/selection 在注册流上下文会重定向到登录页，死路；
        #   [3,null,4] 回退状态注册在设备流里 —— consent 页就是手机扫码后
        #   看到的界面，应在此渲染短信验证选项。扩展的 iPhone UA 规则
        #   正是为这些 /devicephoneverification/* 页面准备的。）
        logger.info(f"QR downgrade: opening device-flow consent tab → "
                    f"{consent_url[:90]}")
        verify_page = await page.context.new_page()
        if spoof_ua:
            await _apply_cdp_ua(verify_page, device=True)
        await verify_page.goto(consent_url, timeout=30000,
                               wait_until="domcontentloaded")
        await verify_page.wait_for_timeout(random.randint(2500, 4500))

        body = ((await verify_page.evaluate(
            "() => document.body ? document.body.innerText : ''")) or "").lower()
        vurl = verify_page.url.lower()
        logger.info(f"QR downgrade: consent tab landed → {vurl[:80]}")
        if "challenge/iap/qrcode" in vurl or "scan the qr code with" in body:
            logger.warning("QR downgrade: consent tab bounced back to the QR page")
            await verify_page.close()
            return None, "qr_bounced_back"
        if "/v3/signin" in vurl:
            logger.warning("QR downgrade: consent tab redirected to the "
                           "sign-in page (dead end) — closing it")
            await verify_page.close()
            return None, "verify_tab_redirected_to_signin"

        await select_sms_option(verify_page)
        logger.info("QR downgrade: verify tab ready (phone/code input)")
        return verify_page, "sms_verify_tab_opened"

    except Exception as e:
        logger.error(f"QR downgrade failed: {e}")
        return None, f"qr_downgrade_error: {e}"


async def downgrade_qr_to_sms(page, is_mobile=False, use_sms_api=False,
                              progress=None, account_task=None,
                              spoof_ua=True):
    """
    Full pipeline (two-tab): QR challenge → [3,null,4] injection → device
    verify tab (phone + 6-digit code via the SMS API) → back to tab A.

    Returns: (success: bool, method: str)
    """
    def _say(desc):
        if progress and account_task:
            try:
                progress.update(account_task, description=desc)
            except Exception:
                pass

    verify_page = None
    try:
        _say("[bold yellow]QR detected — downgrading to SMS...[/]")
        verify_page, method = await start_sms_verification(page, spoof_ua=spoof_ua)
        if verify_page is None:
            return False, method

        if not use_sms_api:
            logger.info("QR downgrade: verify tab reached the phone/code page "
                        "(no SMS API configured — handing page back)")
            return True, "qr_downgraded_no_sms_api"

        _say("[bold yellow]QR downgraded — entering phone via SMS API...[/]")
        from core.phone_bypass import _sms_api_verification
        success, method = await _sms_api_verification(verify_page, is_mobile=False)
        if success:
            logger.info(f"QR downgrade: verification completed via {method}")
            # 验证完成后回到原注册页，等待 crossflow 轮询接续
            try:
                await verify_page.wait_for_timeout(3000)
                await page.reload(timeout=30000, wait_until="domcontentloaded")
            except Exception:
                pass
        return success, method

    except Exception as e:
        logger.error(f"QR downgrade failed: {e}")
        return False, f"qr_downgrade_error: {e}"
