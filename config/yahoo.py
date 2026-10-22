# ============================================
# 📝 YAHOO CONFIG - Signup URLs, form selectors, service codes
#
# Yahoo A/B-tests its signup form. The same account-creation flow is served
# under several `specId` / `altreg` variants, each with a different layout:
#
#   * usernameregsimplified   -> "Existing email" tab  (email + name + birth year)
#   * yidRegfreeformGender    -> name + email + password + DOB + phone
#   * src=ym                  -> "Full name" + new Yahoo email
#
# A linear script that hardcodes one layout breaks the moment Yahoo rotates
# the variant. The runner is therefore written as a state machine that probes
# the live DOM (see core/yahoo_runner.py) and everything that varies between
# variants lives here as selector lists.
# ============================================


class YahooConfig:
    # ═══════════════════════════════════════════════════════════════════════
    #                       SIGNUP ENTRY POINTS
    #  Ordered by preference. The first variant that actually yields a
    #  "create a @yahoo.com address" form wins; the rest are fallbacks.
    # ═══════════════════════════════════════════════════════════════════════
    SIGNUP_URLS = [
        # Creates a Yahoo address and asks for name + password + DOB.
        "https://login.yahoo.com/account/create?altreg=usernameregfreeformgender"
        "&context=reg&specId=yidRegfreeformGender&.intl=us&.lang=en-US",

        # "New Yahoo email" variant - full name in a single field.
        "https://login.yahoo.com/account/create?src=ym&.intl=us&.lang=en-US",

        # Canonical fallback (also the landing page for "Create Yahoo email").
        "https://login.yahoo.com/account/create?specId=usernameregsimplified"
        "&.intl=us&.lang=en-US",
    ]

    # Land here when the account is created. Used for the authoritative
    # "is the account real?" check (the Gmail flow does the same with
    # myaccount.google.com).
    MAIL_URL = "https://mail.yahoo.com/"

    # Where the session should end up once everything succeeded.
    SUCCESS_URL_MARKERS = (
        "mail.yahoo.com",
        "login.yahoo.com/dashboard",
    )

    # ═══════════════════════════════════════════════════════════════════════
    #                            FORM FIELDS
    # ═══════════════════════════════════════════════════════════════════════

    FIRST_NAME = [
        "#reg-firstName",
        "input[name='firstName']",
        "input[data-field-type='firstName']",
        "input[autocomplete='given-name']",
    ]

    LAST_NAME = [
        "#reg-lastName",
        "input[name='lastName']",
        "input[data-field-type='lastName']",
        "input[autocomplete='family-name']",
    ]

    # Yahoo renders the address as [ input ][ @yahoo.com ] - the input only
    # carries the local part. Some variants accept a full address instead;
    # the runner tries the local part first and falls back to the full one.
    EMAIL = [
        "#reg-email",
        "input[name='email']",
        "input[name='user']",
        "input[name='username']",
        "input[data-field-type='email']",
        "input[autocomplete='email']",
    ]

    PASSWORD = [
        "#reg-passwd",
        "input[name='passwd']",
        "input[name='password']",
        "input[data-field-type='password']",
        "input[type='password']",
    ]

    # Simplified variant: a single 4-digit year box (type="tel").
    BIRTH_YEAR_SIMPLE = [
        "#reg-birthYear",
        "input[name='birthYear']",
    ]

    # Full variant: three separate controls.
    BIRTH_MONTH = [
        "select[name='month']",
        "input[name='month']",
        "select[data-field-type='birthMonth']",
    ]

    BIRTH_DAY = [
        "input[name='day']",
        "select[name='day']",
        "input[data-field-type='birthDay']",
    ]

    BIRTH_YEAR_FULL = [
        "input[name='year']",
        "select[name='year']",
        "input[id='year']",
    ]

    # The phone input. NOTE: `reg-birthYear` is also type="tel", so the bare
    # type selector has to exclude it explicitly.
    PHONE = [
        "input[name='phone']",
        "input[name='tel']",
        "input[name='phoneNumber']",
        "input[data-field-type='phone']",
        "input[id='phone']",
        "input[type='tel']:not(#reg-birthYear):not([name='birthYear'])",
    ]

    # Country-code dropdown shown next to the phone input.
    COUNTRY = [
        "select[name='country']",
        "select[name='countryCode']",
        "select[id='country']",
        "select[data-field-type='country']",
    ]

    # @yahoo.com / @myyahoo.com picker.
    DOMAIN = [
        "select[name='domain']",
        "select[data-field-type='domain']",
        "select[id='reg-domain']",
    ]

    # One-time code sent by SMS.
    OTP = [
        "input[name='code']",
        "input[name='verificationCode']",
        "input[name='ycode']",
        "input[name='otp']",
        "input[data-field-type='code']",
        "input[autocomplete='one-time-code']",
        "input[id*='code' i]",
    ]

    # ═══════════════════════════════════════════════════════════════════════
    #                              BUTTONS
    # ═══════════════════════════════════════════════════════════════════════

    SUBMIT = [
        "button[name='signup']",
        "button[type='submit']",
        "button:has-text('Next')",
        "button:has-text('Continue')",
        "button:has-text('Create account')",
    ]

    SEND_CODE = [
        "button:has-text('Send code')",
        "button:has-text('Send')",
        "button:has-text('Next')",
        "button:has-text('Continue')",
        "button[type='submit']",
    ]

    VERIFY = [
        "button:has-text('Verify')",
        "button:has-text('Confirm')",
        "button:has-text('Continue')",
        "button[name='verify']",
        "button[type='submit']",
    ]

    # The landing page has an "Existing email" / "Create Yahoo email" tab
    # switch. We must be on the "Create Yahoo email" tab, otherwise we would
    # link an existing mailbox instead of creating a @yahoo.com address.
    CREATE_YAHOO_TAB = [
        "a:has-text('Create Yahoo email')",
        "button:has-text('Create Yahoo email')",
        "[role='tab']:has-text('Create Yahoo email')",
        "span:has-text('Create Yahoo email')",
    ]

    # ═══════════════════════════════════════════════════════════════════════
    #                              SIGNALS
    # ═══════════════════════════════════════════════════════════════════════

    # Username is already taken -> retry with another one.
    USERNAME_TAKEN = [
        "this username isn't available",
        "this username is not available",
        "already in use",
        "already taken",
        "is unavailable",
        "someone already has this",
    ]

    # Phone rejected (bad format, blocked carrier, too many attempts).
    PHONE_REJECTED = [
        "this phone number is not valid",
        "invalid phone number",
        "please enter a valid phone",
        "this number has been used too many times",
        "we can't verify this number",
        "too many attempts",
        "try again later",
    ]

    # OTP rejected. The list is deliberately specific - a bare "try again"
    # also shows up in harmless copy and would turn a successful signup into
    # a false "code rejected".
    CODE_REJECTED = [
        "that code is invalid",
        "incorrect code",
        "invalid verification code",
        "the code you entered",
        "code has expired",
        "enter the code again",
        "verification code is invalid",
    ]

    # Hard failure.
    FATAL_ERRORS = [
        "we couldn't create your account",
        "something went wrong",
        "an unexpected error",
        "this browser or app may not be secure",
        "account creation is temporarily unavailable",
    ]

    # CAPTCHA present on the page.
    CAPTCHA_MARKERS = [
        "arkoselabs",
        "funcaptcha",
        "hcaptcha",
        "recaptcha",
        "px-captcha",
    ]

    # ═══════════════════════════════════════════════════════════════════════
    #                       SMS / HERO-SMS SERVICE
    # ═══════════════════════════════════════════════════════════════════════
    # HeroSMS is an SMS-Activate protocol clone. Its Yahoo service code is
    # "mb" (see https://hero-sms.com/stubs/handler_api.php?action=getServicesList).
    # Beware: "mm" is Microsoft and "ma" is Mail.ru - only "mb" is Yahoo.
    SMS_SERVICE = "mb"

    # Country ids on HeroSMS. 187 = USA (physical SIM), the most reliable for
    # Yahoo. The runner can auto-pick the cheapest country with stock, see
    # services/hero_sms.py.
    COUNTRY_PRESETS = {
        "usa": 187,
        "uk": 16,
        "canada": 36,
        "australia": 175,
        "japan": 182,
        "france": 78,
        "germany": 43,
        "spain": 56,
        "italy": 86,
        "poland": 15,
        "brazil": 73,
        "mexico": 54,
        "india": 22,
        "indonesia": 6,
        "philippines": 4,
        "turkey": 62,
        "thailand": 52,
        "malaysia": 7,
        "hongkong": 14,
    }

    # English country name per HeroSMS country id - used to pick the right
    # entry in Yahoo's country-code dropdown (the dropdown is labelled
    # "United States (+1)" etc., not by id).
    COUNTRY_NAMES = {
        187: "United States",
        16: "United Kingdom",
        36: "Canada",
        175: "Australia",
        182: "Japan",
        78: "France",
        43: "Germany",
        56: "Spain",
        86: "Italy",
        15: "Poland",
        73: "Brazil",
        54: "Mexico",
        22: "India",
        6: "Indonesia",
        4: "Philippines",
        62: "Turkey",
        52: "Thailand",
        7: "Malaysia",
        14: "Hong Kong",
    }

    # E.164 dial code per HeroSMS country id - needed to split a rented number
    # into (country, local part) because Yahoo shows a country dropdown plus a
    # separate local-number box.
    DIAL_CODES = {
        187: "1", 16: "44", 36: "1", 175: "61", 182: "81", 78: "33",
        43: "49", 56: "34", 86: "39", 15: "48", 73: "55", 54: "52",
        22: "91", 6: "62", 4: "63", 62: "90", 52: "66", 7: "60", 14: "852",
        1: "380", 2: "7", 39: "39", 32: "31", 33: "57", 63: "420",
        43: "49", 49: "31", 50: "65", 84: "84", 65: "56", 41: "41",
        46: "46", 31: "55", 44: "593", 55: "55", 57: "56", 98: "98",
        94: "94", 95: "95", 88: "880", 91: "91", 62: "62", 66: "66",
    }

    # ═══════════════════════════════════════════════════════════════════════
    #                            ACCOUNT RULES
    # ═══════════════════════════════════════════════════════════════════════

    # Yahoo usernames: 4-25 chars, letters/digits/._- , no leading/trailing
    # dot or underscore.
    USERNAME_MIN_LEN = 4
    USERNAME_MAX_LEN = 25

    # Yahoo passwords: 8-40 chars, at least one letter and one digit.
    PASSWORD_MIN_LEN = 8
    PASSWORD_MAX_LEN = 40

    # @yahoo.com is the default; @myyahoo.com is the alternative.
    DEFAULT_DOMAIN = "yahoo.com"
    ALTERNATE_DOMAINS = ("myyahoo.com",)

    # ═══════════════════════════════════════════════════════════════════════
    #                              MAILBOX
    # ═══════════════════════════════════════════════════════════════════════
    IMAP_HOST = "imap.mail.yahoo.com"
    IMAP_PORT = 993

    # Yahoo blocks signups from mainland-China IPs with an HTTP 403 and an
    # "As of November 1st, 2021 ... mainland China" page. The runner detects
    # that page and reports it explicitly instead of failing with a generic
    # "could not find the form" error.
    GEO_BLOCK_MARKERS = [
        "no longer be accessible from mainland china",
        "mainland china",
    ]
