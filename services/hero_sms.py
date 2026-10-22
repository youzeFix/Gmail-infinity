"""
HeroSMS client - SMS-Activate protocol clone, Yahoo-ready.

HeroSMS (https://hero-sms.com) speaks the SMS-Activate `handler_api.php`
protocol verbatim, which is why it can be bolted onto this project with a
couple of dozen lines instead of a bespoke integration:

    GET /stubs/handler_api.php?api_key=KEY&action=getBalance
        -> ACCESS_BALANCE:12.34
    GET /stubs/handler_api.php?api_key=KEY&action=getNumber&service=mb&country=187
        -> ACCESS_NUMBER:1234567:15551234567
    GET /stubs/handler_api.php?api_key=KEY&action=getStatus&id=1234567
        -> STATUS_WAIT_CODE | STATUS_OK:123456 | STATUS_CANCEL
    GET /stubs/handler_api.php?api_key=KEY&action=setStatus&id=1234567&status=6
        -> ACCESS_ACTIVATION          (6 = complete, 8 = cancel + refund)

Why this matters for cost: the project already ships a full SMS-Activate
client, so switching to HeroSMS is a base-URL + service-code change instead
of a new payment integration and a new API surface to maintain.

Cost levers exposed here:
  * `get_prices()`      - read live per-country pricing before renting.
  * `pick_cheapest_country()` - automatically rent from the cheapest country
                          that still has stock for the requested service.
  * `max_price`         - refuse to rent above a price ceiling.
  * `cancel()` refunds an unused activation (status=8).
"""
import asyncio
import json
import logging
import re

import aiohttp

from config.settings import Config

logger = logging.getLogger('gmail_creator_hero_sms')

# Status codes shared with the SMS-Activate protocol.
STATUS_WAIT_CODE = "STATUS_WAIT_CODE"
STATUS_OK = "STATUS_OK"
STATUS_CANCEL = "STATUS_CANCEL"
STATUS_WAIT_RETRY = "STATUS_WAIT_RETRY"

# setStatus codes
SET_STATUS_COMPLETE = 6   # keep the number, release the SMS
SET_STATUS_CANCEL = 8     # cancel and get the money back

DEFAULT_TIMEOUT = 20


def _base_url():
    return getattr(Config, "HERO_SMS_BASE_URL", "https://hero-sms.com/stubs/handler_api.php")


def _api_key():
    return getattr(Config, "HERO_SMS_API_KEY", "") or ""


async def _get(action, session=None, timeout=DEFAULT_TIMEOUT, **params):
    """Call a handler_api.php action and return the raw text body."""
    params = {k: v for k, v in params.items() if v is not None and v != ""}
    params["api_key"] = _api_key()
    params["action"] = action
    url = _base_url()

    own_session = session is None
    session = session or aiohttp.ClientSession()
    try:
        async with session.get(url, params=params,
                               timeout=aiohttp.ClientTimeout(total=timeout)) as resp:
            text = (await resp.text()).strip()
            if resp.status != 200:
                logger.debug(f"hero-sms {action} -> HTTP {resp.status}: {text[:200]}")
            return text
    finally:
        if own_session:
            await session.close()


def api_error(text):
    """
    Normalise an API error.

    SMS-Activate answers with plain text ("BAD_KEY", "NO_NUMBERS", ...),
    HeroSMS answers with JSON ({"title": "BAD_KEY", "details": "..."}).
    Both shapes have to be understood, otherwise a wrong key looks like an
    empty response.
    """
    if not text:
        return None
    if text.startswith("{"):
        try:
            data = json.loads(text)
        except ValueError:
            return None
        title = data.get("title") or data.get("error") or data.get("code")
        return str(title) if title else None
    for marker in ("BAD_KEY", "NO_KEY", "NO_BALANCE", "NO_NUMBERS",
                   "NO_ACTIVATION", "BAD_SERVICE", "BAD_STATUS", "BAD_ACTION",
                   "TOO_MANY", "ERROR"):
        if marker in text:
            return marker
    return None


# ══════════════════════════════════════════════════════════════════════════════
#  Balance & pricing
# ══════════════════════════════════════════════════════════════════════════════

async def get_balance():
    """Return the account balance as a float, or None when unavailable."""
    try:
        text = await _get("getBalance", timeout=10)
        if text.startswith("ACCESS_BALANCE:"):
            return float(text.split(":", 1)[1].strip())
        err = api_error(text)
        if err:
            logger.error(f"hero-sms getBalance failed: {err}")
        else:
            logger.warning(f"hero-sms getBalance -> {text[:120]}")
    except Exception as e:
        logger.warning(f"hero-sms get_balance failed: {e}")
    return None


async def get_prices(service=None, country=None):
    """
    Live price table for a service.

    Returns {country_id: {"cost": float, "count": int}} - empty when the
    provider does not answer (e.g. plan without pricing access).
    """
    service = service or getattr(Config, "HERO_SMS_SERVICE", "mb")
    try:
        text = await _get("getPrices", timeout=15, service=service, country=country)
        err = api_error(text)
        if err:
            logger.warning(f"hero-sms getPrices -> {err}")
            return {}
        if not text:
            logger.warning("hero-sms getPrices -> empty response")
            return {}
        data = json.loads(text)
    except Exception as e:
        logger.warning(f"hero-sms get_prices failed: {e}")
        return {}

    if not isinstance(data, dict):
        return {}

    # Two shapes exist in the wild:
    #   v1: {"187": {"cost": 0.05, "count": 12}}
    #   v2: {"offers": [{"country": 187, "price": 0.05, "count": 12}]}
    prices = {}
    if "offers" in data and isinstance(data["offers"], list):
        for offer in data["offers"]:
            cid = offer.get("country") or offer.get("country_id")
            if cid is None:
                continue
            prices[int(cid)] = {
                "cost": _to_float(offer.get("price", offer.get("cost"))),
                "count": int(offer.get("count", 0) or 0),
            }
        return prices

    for cid, info in data.items():
        try:
            cid_int = int(cid)
        except (TypeError, ValueError):
            continue
        if isinstance(info, dict):
            prices[cid_int] = {
                "cost": _to_float(info.get("cost", info.get("price"))),
                "count": int(info.get("count", 0) or 0),
            }
        else:
            prices[cid_int] = {"cost": _to_float(info), "count": 1}
    return prices


def _to_float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


async def pick_cheapest_country(service=None, max_price=None, require_stock=True):
    """
    Cheapest country id that currently has stock for `service`.

    This is the single biggest cost lever: Yahoo activations are priced per
    country and the spread between the cheapest and the default (USA) can be
    an order of magnitude. Returns None when the price table is unavailable,
    in which case the caller falls back to the configured country.
    """
    prices = await get_prices(service=service)
    if not prices:
        return None

    candidates = []
    for cid, info in prices.items():
        cost = info.get("cost")
        if cost is None:
            continue
        if require_stock and not info.get("count"):
            continue
        if max_price is not None and cost > max_price:
            continue
        candidates.append((cost, cid))

    if not candidates:
        return None

    candidates.sort()
    best_cost, best_cid = candidates[0]
    logger.info(f"hero-sms cheapest country for '{service}': id={best_cid} ${best_cost}")
    return best_cid


# ══════════════════════════════════════════════════════════════════════════════
#  Activation lifecycle
# ══════════════════════════════════════════════════════════════════════════════

async def get_number(service=None, country=None, operator=None, max_price=None):
    """
    Rent a number.

    Returns {"phone": str, "id": str} or None.
    `phone` is the full number in digits (E.164 without the '+').
    """
    service = service or getattr(Config, "HERO_SMS_SERVICE", "mb")

    # Auto-select the cheapest country when the caller did not pin one.
    if country is None:
        configured = getattr(Config, "HERO_SMS_COUNTRY", "")
        if configured:
            country = int(configured)
        else:
            country = await pick_cheapest_country(
                service=service, max_price=max_price)

    if country is None:
        logger.warning("hero-sms: no country could be determined, using 187 (USA)")
        country = 187

    text = await _get("getNumber", timeout=25, service=service, country=country,
                      operator=operator, maxPrice=max_price)

    if text.startswith("ACCESS_NUMBER"):
        parts = text.split(":")
        if len(parts) >= 3:
            return {"phone": parts[2].strip(), "id": parts[1].strip()}
        logger.warning(f"hero-sms getNumber malformed: {text[:120]}")
        return None

    err = api_error(text)
    if err == "NO_NUMBERS":
        logger.warning(f"hero-sms: no numbers available for service={service} country={country}")
    elif err == "NO_BALANCE":
        logger.error("hero-sms: insufficient balance")
    elif err in ("BAD_KEY", "NO_KEY"):
        logger.error("hero-sms: invalid API key")
    elif err:
        logger.warning(f"hero-sms getNumber -> {err}")
    else:
        logger.warning(f"hero-sms getNumber -> {text[:160]}")
    return None


async def get_status(order_id):
    """
    Poll an activation.

    Returns (status, code):
      status = "STATUS_WAIT_CODE" | "STATUS_OK" | "STATUS_CANCEL" | "STATUS_WAIT_RETRY"
      code   = the OTP string when status == "STATUS_OK", otherwise None
    """
    text = await _get("getStatus", timeout=15, id=order_id)

    if text.startswith("STATUS_OK"):
        code = text.split(":", 1)[1].strip() if ":" in text else ""
        # Some providers prefix the message with text: "Your code is 123456".
        digits = re.sub(r"\D", "", code)
        return STATUS_OK, digits or code
    if text.startswith("STATUS_CANCEL"):
        return STATUS_CANCEL, None
    if text.startswith("STATUS_WAIT_RETRY"):
        return STATUS_WAIT_RETRY, None
    if text.startswith("STATUS_WAIT_CODE"):
        return STATUS_WAIT_CODE, None

    err = api_error(text)
    if err in ("NO_ACTIVATION", "BAD_ACTIVATION"):
        logger.warning(f"hero-sms: activation {order_id} not found")
        return STATUS_CANCEL, None
    if err in ("BAD_KEY", "NO_KEY"):
        logger.error("hero-sms: invalid API key")
        return STATUS_CANCEL, None
    if err:
        logger.warning(f"hero-sms getStatus -> {err}")

    return STATUS_WAIT_CODE, None


async def cancel(order_id):
    """Cancel an activation and get the money back (status=8)."""
    try:
        text = await _get("setStatus", timeout=15, id=order_id, status=SET_STATUS_CANCEL)
        logger.info(f"hero-sms activation {order_id} cancelled -> {text[:60]}")
        return True
    except Exception as e:
        logger.warning(f"hero-sms cancel failed for {order_id}: {e}")
        return False


async def complete(order_id):
    """Mark an activation as used (status=6)."""
    try:
        text = await _get("setStatus", timeout=15, id=order_id, status=SET_STATUS_COMPLETE)
        logger.info(f"hero-sms activation {order_id} completed -> {text[:60]}")
        return True
    except Exception as e:
        logger.warning(f"hero-sms complete failed for {order_id}: {e}")
        return False


async def wait_for_code(order_id, wait_time=180, interval=5):
    """Block until the OTP arrives, or the timeout expires. Returns the code."""
    deadline = asyncio.get_running_loop().time() + wait_time
    while asyncio.get_running_loop().time() < deadline:
        try:
            status, code = await get_status(order_id)
            if status == STATUS_OK and code:
                logger.info(f"hero-sms code received: {code}")
                return code
            if status == STATUS_CANCEL:
                logger.warning("hero-sms: activation was cancelled upstream")
                return None
        except Exception as e:
            logger.warning(f"hero-sms poll error: {e}")
        await asyncio.sleep(interval)

    logger.warning("hero-sms: timed out waiting for the code")
    return None


# ══════════════════════════════════════════════════════════════════════════════
#  Phone number helpers
# ══════════════════════════════════════════════════════════════════════════════

def split_number(phone, country_id=None):
    """
    Split a rented number into (country_id, local_number).

    Yahoo shows a country-code dropdown plus a separate local-number box, so
    the '+1 555 123 4567' style value has to be split. The dial code comes
    from YahooConfig.DIAL_CODES; when the country is unknown the number is
    returned untouched so the caller can still try.
    """
    from config.yahoo import YahooConfig

    digits = re.sub(r"\D", "", phone or "")
    if not digits:
        return country_id, ""

    code = YahooConfig.DIAL_CODES.get(country_id)
    if code and digits.startswith(code) and len(digits) > len(code):
        return country_id, digits[len(code):]

    # Fall back to a generic longest-dial-code match.
    best = None
    for cid, dial in YahooConfig.DIAL_CODES.items():
        if dial and digits.startswith(dial) and len(digits) > len(dial):
            if best is None or len(dial) > len(best[1]):
                best = (cid, dial)
    if best:
        return best[0], digits[len(best[1]):]

    return country_id, digits


def country_name_for_id(country_id):
    """Reverse lookup of a HeroSMS country id (used for logging only)."""
    from config.yahoo import YahooConfig

    for name, cid in YahooConfig.COUNTRY_PRESETS.items():
        if cid == country_id:
            return name
    return str(country_id)
