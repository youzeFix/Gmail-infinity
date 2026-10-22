"""
Yahoo runner - account creation as a state machine.

Why a state machine and not a linear script:

Yahoo serves its signup form in several A/B-tested layouts
(specId=usernameregsimplified / yidRegfreeformGender / src=ym). Some show
name + address + password + DOB + phone on ONE screen, others split it into
three screens, and the phone step may or may not be present. A script that
walks a fixed sequence of selectors dies as soon as Yahoo rotates the
variant.

So the flow here does the same thing a human does: look at the page, decide
what state it is in, act, look again. Every field is probed for, every
button is matched by many selectors, and when the flow gets stuck the DOM is
dumped to the log so the exact selector can be added in one edit.

States
    IDENTITY     -> name / birth date
    CREDENTIALS  -> yahoo address + password
    PHONE        -> mobile number (HeroSMS)
    OTP          -> SMS one-time code
    DONE         -> signed in to mail.yahoo.com
"""
import asyncio
import logging
import random
import re

from config.settings import Config
from config.yahoo import YahooConfig
from core.retry_engine import retry_engine, CreationError

logger = logging.getLogger('gmail_creator_yahoo_runner')

try:
    from core.stealth_browser import PlaywrightStealthManager
except ImportError:  # pragma: no cover
    PlaywrightStealthManager = None

# Maximum number of page transitions before we give up on one account.
MAX_STEPS = 14
# How many times we retry the address when Yahoo says it is taken.
MAX_USERNAME_RETRIES = 5


# ══════════════════════════════════════════════════════════════════════════════
#  DOM helpers
# ══════════════════════════════════════════════════════════════════════════════

class YahooDom:
    """Thin, forgiving wrapper around a Playwright page."""

    def __init__(self, page, manager=None):
        self.page = page
        self.manager = manager

    async def find(self, selectors, timeout_ms=3000):
        """First visible element matching any of the selectors."""
        for sel in selectors:
            try:
                el = await self.page.query_selector(sel)
                if el and await el.is_visible():
                    return el
            except Exception:
                continue
        if timeout_ms:
            for sel in selectors:
                try:
                    el = await self.page.wait_for_selector(sel, timeout=timeout_ms)
                    if el and await el.is_visible():
                        return el
                except Exception:
                    continue
        return None

    async def visible(self, selectors, timeout_ms=0):
        return await self.find(selectors, timeout_ms=timeout_ms) is not None

    async def fill(self, selectors, value, typing_delay=True):
        """
        Type into the first matching field.

        Human-style character-by-character typing is used when the stealth
        manager is available (it keeps the key event pattern realistic);
        otherwise it falls back to a plain fill.
        """
        el = await self.find(selectors, timeout_ms=4000)
        if not el:
            return False

        try:
            await el.scroll_into_view_if_needed()
        except Exception:
            pass

        # Clear whatever is in the box first.
        try:
            await el.click()
            await self.page.wait_for_timeout(150)
            await el.fill("")
            await self.page.wait_for_timeout(120)
        except Exception:
            pass

        typed = False
        if typing_delay and self.manager:
            try:
                await el.click()
                await self.page.wait_for_timeout(random.randint(80, 200))
                for i, ch in enumerate(str(value)):
                    await self.page.keyboard.type(ch)
                    delay = random.uniform(35, 110)
                    if i == 0 or i == len(str(value)) - 1:
                        delay += random.uniform(40, 130)
                    await self.page.wait_for_timeout(int(delay))
                typed = True
            except Exception as e:
                logger.debug(f"Yahoo: human typing failed ({e}), using fill()")

        if not typed:
            try:
                await el.fill(str(value))
            except Exception as e:
                logger.warning(f"Yahoo: could not fill field: {e}")
                return False

        # Make sure the framework sees the value (React controlled inputs).
        try:
            await el.dispatch_event("input")
            await el.dispatch_event("change")
        except Exception:
            pass

        await self.page.wait_for_timeout(400)
        return True

    async def select(self, selectors, value, labels=()):
        """Choose an option in a <select>, by value first then by label."""
        el = await self.find(selectors, timeout_ms=3000)
        if not el:
            return False

        for candidate in (value, *labels):
            if candidate is None:
                continue
            try:
                await el.select_option(value=str(candidate))
                await self.page.wait_for_timeout(300)
                return True
            except Exception:
                pass
            try:
                await el.select_option(label=str(candidate))
                await self.page.wait_for_timeout(300)
                return True
            except Exception:
                pass

        # Match on the option text as a last resort.
        try:
            options = await el.query_selector_all("option")
            for opt in options:
                text = (await opt.inner_text()).strip()
                if str(value).lower() in text.lower():
                    await opt.select_option()
                    await self.page.wait_for_timeout(300)
                    return True
        except Exception:
            pass
        return False

    async def click(self, selectors, timeout_ms=3000):
        for sel in selectors:
            try:
                el = await self.page.wait_for_selector(sel, timeout=timeout_ms)
                if el and await el.is_visible():
                    try:
                        await el.scroll_into_view_if_needed()
                    except Exception:
                        pass
                    await el.click()
                    return True
            except Exception:
                continue
        return False

    async def text(self):
        try:
            return (await self.page.evaluate("() => document.body ? document.body.innerText : ''"))
        except Exception:
            return ""

    async def url(self):
        try:
            # page.url is a plain property in Playwright, not a coroutine.
            return (self.page.url or "").lower()
        except Exception:
            return ""

    async def dump(self, label):
        """
        Log every visible form control.

        This is the debugging shortcut that makes a new Yahoo variant a
        five-minute fix instead of an afternoon: when the flow gets stuck the
        log shows exactly which ids/names Yahoo rendered, and one more
        selector has to be added to config/yahoo.py.
        """
        try:
            controls = await self.page.evaluate("""() => {
                const out = [];
                for (const el of document.querySelectorAll('input, select, textarea, button')) {
                    const r = el.getBoundingClientRect();
                    if (r.width === 0 && r.height === 0) continue;
                    out.push({
                        tag: el.tagName.toLowerCase(),
                        type: el.getAttribute('type') || '',
                        id: el.id || '',
                        name: el.getAttribute('name') || '',
                        placeholder: el.getAttribute('placeholder') || '',
                        aria: el.getAttribute('aria-label') || '',
                        value: (el.value || '').slice(0, 40),
                        text: (el.innerText || '').trim().slice(0, 40),
                    });
                }
                return out;
            }""")
        except Exception as e:
            logger.warning(f"Yahoo: DOM dump failed: {e}")
            return

        logger.warning(f"=== Yahoo DOM DUMP [{label}] url={await self.url()} ===")
        for c in controls:
            bits = [c["tag"]]
            if c["type"]:
                bits.append(c["type"])
            if c["id"]:
                bits.append(f"#{c['id']}")
            if c["name"]:
                bits.append(f"name={c['name']}")
            if c["placeholder"]:
                bits.append(f"ph={c['placeholder']}")
            if c["aria"]:
                bits.append(f"aria={c['aria']}")
            if c["value"]:
                bits.append(f"value={c['value']}")
            if c["text"]:
                bits.append(f"text={c['text']}")
            logger.warning("  " + " | ".join(bits))
        logger.warning("=== end dump ===")


# ══════════════════════════════════════════════════════════════════════════════
#  State detection
# ══════════════════════════════════════════════════════════════════════════════

async def _looks_signed_in(dom):
    """
    True when the page is a signed-in Yahoo surface.

    The URL check alone is not enough: after the verification Yahoo can land
    on a couple of different hosts, and the "no form at all" case is a
    reliable fallback (a signup page always renders at least one field).
    """
    url = await dom.url()
    if "mail.yahoo.com" in url:
        return True

    has_form = False
    for selectors in (YahooConfig.FIRST_NAME, YahooConfig.EMAIL,
                      YahooConfig.PASSWORD, YahooConfig.OTP, YahooConfig.PHONE):
        if await dom.visible(selectors, timeout_ms=0):
            has_form = True
            break

    if has_form:
        return False

    # No signup field anywhere and we are not on a signup URL -> signed in.
    if ("account/create" in url or "module/create" in url
            or "/signup" in url or "login.yahoo.com" in url):
        return False
    return True


async def _detect_state(dom):
    """
    Classify the current page.

    The probing is deliberately cheap (no waiting): the runner waits after
    every click anyway, so a slow wait_for_selector per selector would add
    minutes to a batch.
    """
    url = await dom.url()

    # The OTP box is the most specific state, so it is checked first.
    if await dom.visible(YahooConfig.OTP, timeout_ms=0):
        return "OTP"

    has_email = await dom.visible(YahooConfig.EMAIL, timeout_ms=0)
    has_password = await dom.visible(YahooConfig.PASSWORD, timeout_ms=0)
    has_phone = await dom.visible(YahooConfig.PHONE, timeout_ms=0)

    # A one-page variant renders name + address + password + DOB + phone all
    # at once. Those pages are handled as CREDENTIALS: the runner fills the
    # whole form (including the phone) and submits it with a single click.
    # Treating them as PHONE would rent a number before the address even
    # existed, and the form would refuse to submit.
    if has_email and has_password:
        return "CREDENTIALS"

    # A phone-only screen (the credentials are already submitted).
    if has_phone and not (has_email or has_password):
        return "PHONE"

    if await dom.visible(YahooConfig.FIRST_NAME, timeout_ms=0):
        return "IDENTITY"

    # Nothing matched - but the address bar may already tell us the answer.
    if "signup" in url or "create" in url or "module/create" in url:
        return "IDENTITY"

    if await _looks_signed_in(dom):
        return "DONE"

    return "UNKNOWN"


# ══════════════════════════════════════════════════════════════════════════════
#  Form filling
# ══════════════════════════════════════════════════════════════════════════════

async def _fill_birthday(dom, month, day, year):
    """Fill the birth date, in whichever layout Yahoo served."""
    # Simplified layout: a single 4-digit year box.
    if await dom.fill(YahooConfig.BIRTH_YEAR_SIMPLE, str(year)):
        return True

    month_names = ["January", "February", "March", "April", "May", "June",
                   "July", "August", "September", "October", "November", "December"]
    try:
        month_int = int(month)
    except (TypeError, ValueError):
        month_int = 1
    if not (1 <= month_int <= 12):
        month_int = 1
    month_label = month_names[month_int - 1]

    ok = False
    if await dom.select(YahooConfig.BIRTH_MONTH, month_int, labels=(month_label, str(month_int))):
        ok = True
    await dom.fill(YahooConfig.BIRTH_DAY, str(day))
    await dom.fill(YahooConfig.BIRTH_YEAR_FULL, str(year))
    return ok


async def _fill_identity(dom, first_name, last_name, month, day, year):
    """Fill whatever identity fields are on the page."""
    await dom.fill(YahooConfig.FIRST_NAME, first_name)
    await dom.fill(YahooConfig.LAST_NAME, last_name)
    await _fill_birthday(dom, month, day, year)


async def _fill_credentials(dom, username, password, domain):
    """
    Fill the Yahoo address and the password.

    Yahoo renders the address as [input][@yahoo.com], so the local part goes
    into the box. If the variant expects a full address the fallback appends
    the domain - Yahoo strips it again on submit.
    """
    await dom.fill(YahooConfig.EMAIL, username)

    # Pick the domain explicitly when the variant offers a picker.
    try:
        await dom.select(YahooConfig.DOMAIN, domain, labels=(domain,))
    except Exception:
        pass

    await dom.fill(YahooConfig.PASSWORD, password)


async def _wait_for_username_check(dom, seconds=4):
    """
    Give Yahoo a moment to validate the address.

    Yahoo shows "This username isn't available" asynchronously. Clicking
    Next before the check finished produces a confusing empty-page error, so
    we simply wait a couple of seconds.
    """
    deadline = asyncio.get_running_loop().time() + seconds
    while asyncio.get_running_loop().time() < deadline:
        text = (await dom.text()).lower()
        if any(sig.lower() in text for sig in YahooConfig.USERNAME_TAKEN):
            return False
        if "available" in text and "isn't available" not in text:
            return True
        await asyncio.sleep(0.5)
    return True


def _alternate_username(base, attempt):
    """Build another candidate when Yahoo says the address is taken."""
    cleaned = re.sub(r"[^a-zA-Z0-9._-]", "", base) or "user"
    cleaned = cleaned.strip("._-") or "user"
    suffixes = [
        str(random.randint(10, 99)),
        str(random.randint(1000, 9999)),
        str(random.randint(100, 999)) + random.choice("abcdefghij"),
        "".join(random.choices("abcdefghijklmnopqrstuvwxyz", k=3)),
    ]
    suffix = suffixes[attempt % len(suffixes)]
    return (cleaned[: YahooConfig.USERNAME_MAX_LEN - len(suffix)] + suffix).lower()


# ══════════════════════════════════════════════════════════════════════════════
#  Pre-warming
# ══════════════════════════════════════════════════════════════════════════════

async def _yahoo_prewarm(page, minutes=0):
    """
    Build a believable browsing history before registering.

    Yahoo's anti-abuse system looks at whether the browser has ever visited
    Yahoo properties. A short session on mail.yahoo.com / news.yahoo.com /
    search.yahoo.com is enough - and far cheaper than solving extra
    challenges later.
    """
    if not getattr(Config, "YAHOO_PREWARM", True):
        return

    logger.info("[YAHOO PREWARM] Building a browsing session...")

    async def visit(url, wait_range=(2000, 4500)):
        try:
            await page.goto(url, timeout=20000, wait_until="domcontentloaded")
            await page.wait_for_timeout(random.randint(*wait_range))
            return True
        except Exception as e:
            logger.debug(f"[YAHOO PREWARM] {url} failed: {e}")
            return False

    await visit("https://www.yahoo.com/")
    await visit("https://news.yahoo.com/", (3000, 6000))

    # A real search raises the trust signal far more than a page view.
    try:
        await page.goto("https://search.yahoo.com/search?p=email+provider+comparison",
                        timeout=20000, wait_until="domcontentloaded")
        await page.wait_for_timeout(random.randint(2500, 5000))
        try:
            results = await page.query_selector_all("h3.title a, a h3")
            if results:
                await results[random.randint(0, min(2, len(results) - 1))].click(timeout=4000)
                await page.wait_for_timeout(random.randint(3000, 7000))
        except Exception:
            pass
    except Exception:
        pass

    await visit("https://mail.yahoo.com/", (2500, 5000))
    logger.info("[YAHOO PREWARM] Session built")


# ══════════════════════════════════════════════════════════════════════════════
#  Signup navigation
# ══════════════════════════════════════════════════════════════════════════════

async def _open_signup(dom, progress, account_task):
    """
    Load a signup variant that can actually create a Yahoo address.

    Yahoo also serves an "Existing email" variant (email + name + birth
    year, no password). Filling that form would LINK an existing mailbox
    instead of creating a @yahoo.com address, so a variant is only accepted
    when it carries a password field or a @yahoo.com domain picker.

    Returns True on success. When Yahoo geo-blocks the request (mainland
    China) it says so explicitly instead of pretending the form is missing.
    """
    for url in YahooConfig.SIGNUP_URLS:
        try:
            if progress and account_task:
                progress.update(account_task, description=f"[cyan]Opening Yahoo signup...[/]")

            await dom.page.goto(url, timeout=30000, wait_until="domcontentloaded")
            await dom.page.wait_for_timeout(random.randint(2000, 4000))

            text = (await dom.text()).lower()
            if any(marker.lower() in text for marker in YahooConfig.GEO_BLOCK_MARKERS):
                logger.error("Yahoo is not reachable from this IP (mainland China geo-block).")
                return False

            # Switch to the "Create Yahoo email" tab when Yahoo shows one.
            await dom.click(YahooConfig.CREATE_YAHOO_TAB, timeout_ms=1500)
            await dom.page.wait_for_timeout(1500)

            if not await dom.visible(YahooConfig.FIRST_NAME, timeout_ms=6000):
                logger.debug(f"Yahoo variant did not render a form: {url[:70]}")
                continue

            creates_address = (
                await dom.visible(YahooConfig.PASSWORD, timeout_ms=2500)
                or await dom.visible(YahooConfig.DOMAIN, timeout_ms=1500)
            )
            if not creates_address:
                logger.info("Yahoo variant is the 'Existing email' form - skipping it "
                            "(it links a mailbox instead of creating an address)")
                continue

            logger.info(f"Yahoo signup form loaded: {url[:70]}")
            return True

        except Exception as e:
            logger.debug(f"Yahoo signup URL failed: {e}")
            await dom.page.wait_for_timeout(random.randint(1500, 3000))

    return False


async def _confirm_account(dom):
    """
    Authoritative check that the account really exists.

    Mirrors the Gmail flow: instead of trusting the page text, we open
    mail.yahoo.com and see whether the session is actually signed in.
    """
    try:
        await dom.page.goto(YahooConfig.MAIL_URL, timeout=25000, wait_until="domcontentloaded")
        await dom.page.wait_for_timeout(random.randint(3000, 6000))
    except Exception as e:
        logger.debug(f"Yahoo: mail.yahoo.com unreachable: {e}")
        return False, f"error: {e}"

    url = await dom.url()
    text = (await dom.text()).lower()

    if "mail.yahoo.com" in url:
        bounced = any(s in text[:800] for s in (
            "sign in", "log in", "create a yahoo account",
            "sign in to yahoo mail",
        ))
        if not bounced:
            return True, "signed in on mail.yahoo.com"
        return False, f"bounced to the sign-in page ({url[:70]})"

    if "login.yahoo.com" in url and any(m in url for m in YahooConfig.SUCCESS_URL_MARKERS):
        return True, "signed in on the Yahoo dashboard"

    return False, f"not signed in (url={url[:70]})"


# ══════════════════════════════════════════════════════════════════════════════
#  Main flow
# ══════════════════════════════════════════════════════════════════════════════

async def async_yahoo_flow(i, num_accounts, username, first_name, last_name,
                           password, progress, account_task, proxy,
                           month=None, day=None, year=None,
                           use_sms_api=True, domain=None):
    """Create one Yahoo account. Returns (success: bool, reason: str)."""
    if PlaywrightStealthManager is None:
        logger.error("Playwright is not installed: pip install playwright && playwright install chromium")
        return False, CreationError.BROWSER_CRASH

    domain = domain or getattr(Config, "YAHOO_DOMAIN", YahooConfig.DEFAULT_DOMAIN)

    manager = PlaywrightStealthManager()
    try:
        # Desktop UA on purpose: Yahoo serves the phone form (not a QR
        # challenge) on desktop, and the desktop layout is far more stable
        # than the mobile one.
        if not await manager.initialize(proxy=proxy, is_premium=False):
            return False, CreationError.BROWSER_CRASH

        page = manager.page
        dom = YahooDom(page, manager)

        # ── Pre-warm ──────────────────────────────────────────────────────
        if progress and account_task:
            progress.update(account_task, completed=8, description="[cyan]Warming up the session...[/]")
        await _yahoo_prewarm(page)

        # ── Open the form ─────────────────────────────────────────────────
        if progress and account_task:
            progress.update(account_task, completed=15, description="[cyan]Opening Yahoo signup...[/]")
        if not await _open_signup(dom, progress, account_task):
            await dom.dump("signup-open-failed")
            return False, CreationError.TIMEOUT

        # ── State machine ─────────────────────────────────────────────────
        current_username = username
        username_attempt = 0
        filled_credentials = False
        otp_done = False
        last_state = None
        # The HeroSMS activation is owned by the runner because it has to
        # survive the transition from the signup form to the OTP screen.
        activation = None

        for step in range(MAX_STEPS):
            state = await _detect_state(dom)

            if state != last_state:
                logger.info(f"Yahoo step {step}: state={state} url={await dom.url()}")
                last_state = state

            if state == "DONE":
                break

            # ── CAPTCHA? ──────────────────────────────────────────────────
            from core.yahoo_verification import detect_captcha, solve_captcha_if_present
            if await detect_captcha(page):
                if progress and account_task:
                    progress.update(account_task, description="[yellow]Solving CAPTCHA...[/]")
                if not await solve_captcha_if_present(page, progress, account_task):
                    await dom.dump("captcha")
                    return False, CreationError.CAPTCHA

            # ── OTP ────────────────────────────────────────────────────────
            if state == "OTP" and not otp_done:
                from core import yahoo_verification as ver

                if progress and account_task:
                    progress.update(account_task, completed=70,
                                    description="[yellow]Waiting for the SMS code...[/]")

                # The activation normally already exists: the phone box was on
                # the signup form and pressing Next triggered the SMS.
                if not activation:
                    activation = await ver.rent_number()
                    if not activation:
                        return False, CreationError.PHONE_REQUIRED
                    if not await ver.fill_phone_field(page, activation):
                        return False, CreationError.PHONE_REQUIRED
                    await ver.request_code(page)

                code = await ver.wait_for_code(activation["id"])
                if not code:
                    await ver.release(activation["id"], success=False)
                    return False, CreationError.PHONE_REQUIRED

                if not await ver.submit_code(page, code):
                    await ver.release(activation["id"], success=False)
                    return False, CreationError.PHONE_REQUIRED

                body = (await dom.text()).lower()
                if any(sig.lower() in body for sig in YahooConfig.CODE_REJECTED):
                    logger.warning("Yahoo rejected the verification code")
                    await ver.release(activation["id"], success=False)
                    return False, CreationError.PHONE_REQUIRED

                await ver.release(activation["id"], success=True)
                otp_done = True
                filled_credentials = True
                await page.wait_for_timeout(2500)
                continue

            # ── PHONE as a dedicated screen ────────────────────────────────
            if state == "PHONE" and not otp_done:
                if progress and account_task:
                    progress.update(account_task, completed=60, description="[yellow]Requesting a phone number...[/]")
                from core.yahoo_verification import handle_phone_verification
                ok, method, info = await handle_phone_verification(
                    page, progress=progress, account_task=account_task,
                    use_sms_api=use_sms_api)
                if not ok:
                    logger.error(f"Yahoo verification failed: {method}")
                    return False, CreationError.PHONE_REQUIRED
                otp_done = True
                filled_credentials = True
                await page.wait_for_timeout(2000)
                continue

            # ── IDENTITY / CREDENTIALS ─────────────────────────────────────
            text = (await dom.text()).lower()
            if any(sig.lower() in text for sig in YahooConfig.FATAL_ERRORS):
                logger.error("Yahoo showed a fatal error page")
                await dom.dump("fatal-error")
                return False, CreationError.IP_FLAGGED

            if state in ("IDENTITY", "CREDENTIALS", "UNKNOWN"):
                await _fill_identity(dom, first_name, last_name, month, day, year)

                if not filled_credentials:
                    await _fill_credentials(dom, current_username, password, domain)
                    await _wait_for_username_check(dom)

                    body = (await dom.text()).lower()
                    if any(sig.lower() in body for sig in YahooConfig.USERNAME_TAKEN):
                        username_attempt += 1
                        if username_attempt > MAX_USERNAME_RETRIES:
                            return False, CreationError.USERNAME_TAKEN
                        new_name = _alternate_username(current_username, username_attempt)
                        logger.warning(f"Yahoo: '{current_username}' taken, retrying with '{new_name}'")
                        current_username = new_name
                        await dom.fill(YahooConfig.EMAIL, current_username)
                        await _wait_for_username_check(dom)
                        if progress and account_task:
                            progress.update(account_task,
                                            description=f"[yellow]Address taken, trying {current_username}[/]")
                else:
                    # Credentials are already in place; only refill if the
                    # page was re-rendered and cleared them.
                    await dom.fill(YahooConfig.EMAIL, current_username)
                    await dom.fill(YahooConfig.PASSWORD, password)

                # The one-page variant carries the phone box on the same
                # form, so the number has to be in place BEFORE the single
                # "Next" click submits everything.
                if await dom.visible(YahooConfig.PHONE, timeout_ms=800):
                    from core import yahoo_verification as ver
                    if activation is None:
                        if progress and account_task:
                            progress.update(account_task, completed=55,
                                            description="[yellow]Renting an SMS number...[/]")
                        activation = await ver.rent_number()
                        if not activation:
                            return False, CreationError.PHONE_REQUIRED
                    if not await ver.fill_phone_field(page, activation):
                        return False, CreationError.PHONE_REQUIRED

                if progress and account_task:
                    progress.update(account_task, completed=45, description="[cyan]Submitting the form...[/]")

                await dom.click(YahooConfig.SUBMIT, timeout_ms=3000)
                await page.wait_for_timeout(random.randint(3500, 5000))

                # Did Yahoo reject the address?
                body = (await dom.text()).lower()
                if any(sig.lower() in body for sig in YahooConfig.USERNAME_TAKEN):
                    username_attempt += 1
                    if username_attempt > MAX_USERNAME_RETRIES:
                        return False, CreationError.USERNAME_TAKEN
                    current_username = _alternate_username(current_username, username_attempt)
                    logger.warning(f"Yahoo: address rejected, retrying with '{current_username}'")
                    await dom.fill(YahooConfig.EMAIL, current_username)
                    await _wait_for_username_check(dom)
                    await dom.click(YahooConfig.SUBMIT, timeout_ms=3000)
                    await page.wait_for_timeout(random.randint(3000, 4500))
                    continue

                # Did Yahoo reject the phone number that was on the form?
                if any(sig.lower() in body for sig in YahooConfig.PHONE_REJECTED):
                    logger.warning("Yahoo: the phone number on the form was rejected")
                    await dom.dump("phone-rejected")
                    if activation:
                        from core import yahoo_verification as ver
                        await ver.release(activation["id"], success=False)
                    return False, CreationError.PHONE_REQUIRED

                filled_credentials = True
                continue

            # ── Nothing actionable ─────────────────────────────────────────
            await dom.dump(f"stuck-{state}")
            logger.error(f"Yahoo: stuck in state '{state}'")
            return False, CreationError.UNKNOWN

        # ── Verify ─────────────────────────────────────────────────────────
        if progress and account_task:
            progress.update(account_task, completed=90, description="[cyan]Verifying the account...[/]")

        ok, detail = await _confirm_account(dom)
        if not ok:
            logger.error(f"Yahoo: account creation NOT confirmed - {detail}")
            await dom.dump("verify-failed")
            return False, CreationError.UNKNOWN

        email = f"{current_username}@{domain}"
        logger.info(f"Yahoo account VERIFIED: {email}")

        # ── Persist ────────────────────────────────────────────────────────
        try:
            from core.account_manager import account_manager
            account_manager.save(
                email=email,
                password=password,
                first_name=first_name,
                last_name=last_name,
                proxy=proxy or "",
                strategy="yahoo",
                sms_service="hero" if otp_done or phone_done else "",
                birthday=f"{month}/{day}/{year}",
                gender="",
            )
        except Exception as e:
            logger.error(f"Yahoo: could not save the account: {e}")

        try:
            from core.ui import print_success
            print_success(f"CREATED: {email} | Password: {password}")
        except Exception:
            pass

        try:
            from core.telegram_notifier import notifier
            notifier.notify_account_created(
                email=email, password=password, strategy="yahoo", proxy=proxy or "")
        except Exception:
            pass

        if progress and account_task:
            progress.update(account_task, completed=100,
                            description=f"[bold green]SUCCESS: {email}[/]")

        return True, "success"

    except Exception as e:
        logger.error(f"Yahoo flow crashed: {e}", exc_info=True)
        return False, CreationError.UNKNOWN
    finally:
        await manager.close()


def run_yahoo_flow(i, num_accounts, username, first_name, last_name, password,
                   progress, account_task, proxy,
                   month=None, day=None, year=None,
                   use_sms_api=True, domain=None):
    """Synchronous wrapper around async_yahoo_flow()."""
    if month is None or day is None or year is None:
        month, day, year = "1", "1", "1990"
    if domain is None:
        domain = getattr(Config, "YAHOO_DOMAIN", YahooConfig.DEFAULT_DOMAIN)

    result = asyncio.run(async_yahoo_flow(
        i, num_accounts, username, first_name, last_name, password,
        progress, account_task, proxy, month, day, year, use_sms_api, domain))

    if isinstance(result, tuple):
        success, reason = result
        retry_engine.record_attempt("yahoo", bool(success),
                                     None if success else reason)
        return bool(success), reason
    return bool(result), "success"
