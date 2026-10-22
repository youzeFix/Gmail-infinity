"""
Yahoo verification - phone number + SMS one-time code.

Yahoo asks for a mobile number during signup and sends a 6-digit code to it.
The tricky part is that the phone box is NOT always a separate screen: on the
`yidRegfreeformGender` variant it sits on the same page as the name, the
address and the password, and the whole form is submitted with one click.

So the lifecycle is exposed as small steps and the runner owns the state:

    rent_number()          -> buy an activation on HeroSMS
    fill_phone_field()     -> put the number into Yahoo's form
    request_code()         -> press "Send code"
    wait_for_code()        -> poll HeroSMS for the OTP
    submit_code()          -> type the OTP and confirm

`handle_phone_verification()` glues those together for the case where Yahoo
does serve the phone as its own screen.
"""
import asyncio
import logging
import re

from config.settings import Config
from config.yahoo import YahooConfig

logger = logging.getLogger('gmail_creator_yahoo_verify')

# How long to wait for the SMS to arrive.
CODE_WAIT_SECONDS = 180
CODE_POLL_INTERVAL = 5


# ══════════════════════════════════════════════════════════════════════════════
#  Small DOM helpers
# ══════════════════════════════════════════════════════════════════════════════

async def _first_visible(page, selectors, timeout_ms=4000):
    """Return the first visible element matching any selector."""
    for sel in selectors:
        try:
            el = await page.query_selector(sel)
            if el and await el.is_visible():
                return el
        except Exception:
            continue
        # A short wait per selector keeps the helper usable for late-rendering
        # fields without stalling on every miss.
        try:
            el = await page.wait_for_selector(sel, timeout=min(timeout_ms, 1200))
            if el and await el.is_visible():
                return el
        except Exception:
            continue
    return None


async def _click_first(page, selectors, timeout_ms=3000):
    for sel in selectors:
        try:
            el = await page.wait_for_selector(sel, timeout=timeout_ms)
            if el and await el.is_visible():
                await el.scroll_into_view_if_needed()
                await el.click()
                return True
        except Exception:
            continue
    return False


async def _body_text(page):
    try:
        return (await page.evaluate("() => document.body ? document.body.innerText : ''"))
    except Exception:
        return ""


# ══════════════════════════════════════════════════════════════════════════════
#  Country dropdown
# ══════════════════════════════════════════════════════════════════════════════

async def _select_country(page, country_id):
    """
    Point Yahoo's country dropdown at `country_id`.

    Yahoo labels the options "United States (+1)" and stores the dial code in
    the option value, so the value is tried first and the visible text is the
    fallback.
    """
    select_el = await _first_visible(page, YahooConfig.COUNTRY, timeout_ms=3000)
    if not select_el:
        logger.info("Yahoo: no country dropdown on this variant")
        return False

    dial = YahooConfig.DIAL_CODES.get(country_id, "")
    name = YahooConfig.COUNTRY_NAMES.get(country_id, "")

    attempts = []
    if dial:
        attempts.append(("value", dial))
        attempts.append(("value", "+" + dial))
    if name:
        attempts.append(("label", name))
        attempts.append(("label", f"{name} (+{dial})" if dial else name))

    for how, arg in attempts:
        try:
            if how == "value":
                await select_el.select_option(value=arg)
            else:
                await select_el.select_option(label=arg)
            logger.info(f"Yahoo: country set to {name} (+{dial})")
            return True
        except Exception:
            continue

    # Last resort: pick the option whose visible text mentions the country.
    try:
        options = await select_el.query_selector_all("option")
        for opt in options:
            text = (await opt.inner_text()).strip()
            if name and name.lower() in text.lower():
                await opt.select_option()
                logger.info(f"Yahoo: country set via option text '{text}'")
                return True
    except Exception:
        pass

    logger.warning(f"Yahoo: could not select country id={country_id}")
    return False


# ══════════════════════════════════════════════════════════════════════════════
#  Activation lifecycle - the individual steps
# ══════════════════════════════════════════════════════════════════════════════

async def rent_number():
    """
    Buy an activation on HeroSMS.

    Returns {"phone", "id", "country", "local"} or None.
    """
    try:
        from services import hero_sms
    except ImportError:
        logger.error("Yahoo: services.hero_sms is not importable")
        return None

    if not getattr(Config, "HERO_SMS_API_KEY", ""):
        logger.error("Yahoo: HERO_SMS_API_KEY is not set")
        return None

    service = getattr(Config, "HERO_SMS_SERVICE", YahooConfig.SMS_SERVICE)
    max_price = getattr(Config, "HERO_SMS_MAX_PRICE", None)
    operator = getattr(Config, "HERO_SMS_OPERATOR", None)

    rental = await hero_sms.get_number(service=service, operator=operator,
                                       max_price=max_price)
    if not rental:
        return None

    phone_full = rental["phone"]
    country_id = await _guess_country(phone_full)
    local_number = hero_sms.split_number(phone_full, country_id)[1]

    logger.info(f"Yahoo: rented {phone_full} (country={country_id}, local={local_number})")
    return {
        "phone": phone_full,
        "id": rental["id"],
        "country": country_id,
        "local": local_number,
    }


async def fill_phone_field(page, activation):
    """Put the rented number into Yahoo's form."""
    phone_input = await _first_visible(page, YahooConfig.PHONE, timeout_ms=8000)
    if not phone_input:
        logger.warning("Yahoo: no phone input on the page")
        return False

    has_country_dropdown = bool(
        await _first_visible(page, YahooConfig.COUNTRY, timeout_ms=1500))

    if has_country_dropdown:
        await _select_country(page, activation.get("country"))
        value = activation.get("local") or activation.get("phone")
    else:
        # Single-box variant: the full international number goes in.
        value = activation.get("phone")

    try:
        await phone_input.scroll_into_view_if_needed()
        await phone_input.click()
        await page.wait_for_timeout(200)
        await phone_input.fill("")
        await page.wait_for_timeout(150)
        await phone_input.fill(value)
        await page.wait_for_timeout(500)
    except Exception as e:
        logger.warning(f"Yahoo: could not fill the phone field: {e}")
        return False

    return True


async def request_code(page):
    """Press the button that makes Yahoo send the SMS."""
    clicked = await _click_first(page, YahooConfig.SEND_CODE, timeout_ms=2500)
    await page.wait_for_timeout(3500)
    return clicked


async def submit_code(page, code):
    """Type the OTP into the code box and confirm."""
    otp_input = await _first_visible(page, YahooConfig.OTP, timeout_ms=10000)
    if not otp_input:
        logger.warning("Yahoo: the code input is not on the page")
        return False

    try:
        await otp_input.scroll_into_view_if_needed()
        await otp_input.click()
        await page.wait_for_timeout(200)
        await otp_input.fill("")
        await page.wait_for_timeout(150)
        await otp_input.fill(code)
        await page.wait_for_timeout(600)
    except Exception as e:
        logger.warning(f"Yahoo: could not fill the code field: {e}")
        return False

    await _click_first(page, YahooConfig.VERIFY, timeout_ms=2500)
    await page.wait_for_timeout(4000)
    return True


async def wait_for_code(order_id, wait_time=CODE_WAIT_SECONDS):
    """Poll HeroSMS until the OTP arrives."""
    from services import hero_sms
    return await hero_sms.wait_for_code(order_id, wait_time=wait_time,
                                        interval=CODE_POLL_INTERVAL)


async def release(order_id, success=True):
    """Finish (or refund) an activation."""
    try:
        from services import hero_sms
        if success:
            await hero_sms.complete(order_id)
        else:
            await hero_sms.cancel(order_id)
    except Exception as e:
        logger.warning(f"Yahoo: could not release activation {order_id}: {e}")


# ══════════════════════════════════════════════════════════════════════════════
#  Convenience wrapper for the dedicated phone screen
# ══════════════════════════════════════════════════════════════════════════════

async def handle_phone_verification(page, progress=None, account_task=None,
                                    use_sms_api=True):
    """
    Drive Yahoo's phone + SMS code step as a self-contained screen.

    Returns (success: bool, method: str, info: dict)
    """
    info = {}

    if not use_sms_api:
        logger.warning("Yahoo: phone step reached but SMS API is disabled")
        return False, "sms_disabled", info

    activation = await rent_number()
    if not activation:
        return False, "sms_no_number", info
    info.update(activation)

    try:
        if progress and account_task:
            progress.update(account_task, description="[yellow]Requesting a phone number...[/]")

        if not await fill_phone_field(page, activation):
            await release(activation["id"], success=False)
            return False, "sms_no_phone_input", info

        if progress and account_task:
            progress.update(account_task, description="[yellow]Requesting the Yahoo SMS code...[/]")

        await request_code(page)

        text = (await _body_text(page)).lower()
        if any(sig.lower() in text for sig in YahooConfig.PHONE_REJECTED):
            logger.warning("Yahoo rejected the rented number")
            await release(activation["id"], success=False)
            return False, "sms_phone_rejected", info

        # The code box may need a second nudge on some variants.
        if not await _first_visible(page, YahooConfig.OTP, timeout_ms=8000):
            await _click_first(page, YahooConfig.SEND_CODE, timeout_ms=2000)
            await page.wait_for_timeout(2500)

        if not await _first_visible(page, YahooConfig.OTP, timeout_ms=8000):
            logger.warning("Yahoo: the code input never appeared")
            await release(activation["id"], success=False)
            return False, "sms_no_code_input", info

        if progress and account_task:
            progress.update(account_task, description="[yellow]Waiting for the SMS code...[/]")

        code = await wait_for_code(activation["id"])
        if not code:
            await release(activation["id"], success=False)
            return False, "sms_timeout", info

        if not await submit_code(page, code):
            await release(activation["id"], success=False)
            return False, "sms_no_code_input", info

        text = (await _body_text(page)).lower()
        if any(sig.lower() in text for sig in YahooConfig.CODE_REJECTED):
            logger.warning("Yahoo rejected the verification code")
            await release(activation["id"], success=False)
            return False, "sms_code_rejected", info

        await release(activation["id"], success=True)
        logger.info("Yahoo: phone verification completed")
        return True, "sms_hero", info

    except Exception as e:
        logger.error(f"Yahoo phone verification crashed: {e}", exc_info=True)
        if info.get("id"):
            await release(info["id"], success=False)
        return False, "sms_error", info


# ══════════════════════════════════════════════════════════════════════════════
#  Helpers
# ══════════════════════════════════════════════════════════════════════════════

async def _guess_country(phone):
    """
    Work out which HeroSMS country a rented number belongs to.

    HeroSMS returns bare digits, so the country is derived from the dial
    code. The configured country wins when the number matches it, otherwise
    the longest matching dial code is used.
    """
    digits = re.sub(r"\D", "", phone or "")
    if not digits:
        return None

    configured = getattr(Config, "HERO_SMS_COUNTRY", "")
    if configured:
        try:
            cid = int(configured)
            dial = YahooConfig.DIAL_CODES.get(cid, "")
            if dial and digits.startswith(dial):
                return cid
        except (TypeError, ValueError):
            pass

    best = None
    for cid, dial in YahooConfig.DIAL_CODES.items():
        if dial and digits.startswith(dial) and len(digits) > len(dial):
            if best is None or len(dial) > len(best[1]):
                best = (cid, dial)
    return best[0] if best else None


async def detect_captcha(page):
    """True when the page currently shows a CAPTCHA widget."""
    try:
        html = (await page.content()).lower()
    except Exception:
        return False
    return any(marker in html for marker in YahooConfig.CAPTCHA_MARKERS)


async def solve_captcha_if_present(page, progress=None, account_task=None):
    """
    Try to solve a Yahoo CAPTCHA with the configured solver.

    Yahoo serves hCaptcha / Arkose Labs. Both need a solver that supports
    them - plain reCAPTCHA solvers will not work here.
    """
    if not await detect_captcha(page):
        return False

    logger.warning("Yahoo: a CAPTCHA widget is present on the page")
    if progress and account_task:
        progress.update(account_task, description="[yellow]CAPTCHA detected...[/]")

    site_key = await page.evaluate("""() => {
        const el = document.querySelector('[data-sitekey]');
        if (el) return el.getAttribute('data-sitekey');
        const iframe = document.querySelector('iframe[src*="hcaptcha"]');
        if (iframe) return 'HCAPTCHA';
        if (document.querySelector('[id*="arkose"], [class*="arkose"]')) return 'ARKOSE';
        return null;
    }""")
    if not site_key:
        logger.warning("Yahoo: CAPTCHA detected but no site key could be read")
        return False

    try:
        from core.captcha_solver import CaptchaSolver
        token = await asyncio.to_thread(CaptchaSolver.solve, site_key, page.url)
    except Exception as e:
        logger.error(f"Yahoo: captcha solver failed: {e}")
        return False

    if not token:
        return False

    await page.evaluate("""(token) => {
        const el = document.getElementById('g-recaptcha-response')
                  || document.querySelector('textarea[name="g-recaptcha-response"]');
        if (el) { el.value = token; el.style.display = 'none'; }
        if (typeof hcaptcha !== 'undefined') {
            try { hcaptcha.getResponse(); } catch (e) {}
        }
        for (const cb of (window.___grecaptcha_cfg?.clients || {})) {
            try { cb.R.callback(token); } catch (e) {}
        }
    }""", token)
    await page.wait_for_timeout(1500)
    return True
