"""
Account Health Checker - Verify that created accounts still work
Attempts IMAP login to check if account is active/suspended/locked.
"""
import logging
import imaplib
import time
from datetime import datetime

logger = logging.getLogger('gmail_creator_health')


class AccountHealthChecker:
    """
    Verifies that a created account is still usable by logging in over IMAP.

    The host defaults to Gmail but is read from the config, so the same
    checker works for Yahoo (imap.mail.yahoo.com) without a code change.
    """

    IMAP_HOST = "imap.gmail.com"
    IMAP_PORT = 993

    @classmethod
    def _host(cls):
        try:
            from config.settings import Config
            return getattr(Config, "YAHOO_IMAP_HOST", None) or cls.IMAP_HOST
        except Exception:
            return cls.IMAP_HOST

    @classmethod
    def _port(cls):
        try:
            from config.settings import Config
            return int(getattr(Config, "YAHOO_IMAP_PORT", 993) or 993)
        except Exception:
            return cls.IMAP_PORT

    @staticmethod
    def check_single(email, password):
        """
        Check if an account is accessible via IMAP.
        Returns: dict with status, message, checked_at
        """
        result = {
            "email": email,
            "status": "unknown",
            "message": "",
            "checked_at": datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
        }

        try:
            mail = imaplib.IMAP4_SSL(
                AccountHealthChecker._host(),
                AccountHealthChecker._port(),
                timeout=15,
            )
            mail.login(email, password)
            mail.select("INBOX")
            mail.logout()
            result["status"] = "active"
            result["message"] = "Login successful"
        except imaplib.IMAP4.error as e:
            err = str(e).lower()
            if "invalid" in err or "credentials" in err:
                result["status"] = "password_changed"
                result["message"] = "Invalid credentials — password may have been changed"
            elif "web login" in err or "less secure" in err:
                result["status"] = "locked"
                result["message"] = "Account requires web login — may be locked"
            elif "suspended" in err or "disabled" in err:
                result["status"] = "suspended"
                result["message"] = "Account suspended by the provider"
            else:
                result["status"] = "error"
                result["message"] = str(e)
        except ConnectionError:
            result["status"] = "network_error"
            result["message"] = "Cannot connect to the IMAP server"
        except Exception as e:
            result["status"] = "error"
            result["message"] = str(e)

        return result

    @staticmethod
    def check_all(accounts, delay_between=2):
        """
        Check multiple accounts. Returns list of result dicts.
        Adds delay between checks to avoid rate limiting.
        """
        results = []
        for acc in accounts:
            email = acc.get("email", "")
            password = acc.get("password", "")
            if not email or not password:
                continue
            result = AccountHealthChecker.check_single(email, password)
            results.append(result)
            logger.info(f"Health check: {email} -> {result['status']}")
            time.sleep(delay_between)
        return results

    @staticmethod
    def get_summary(results):
        """Summarize health check results."""
        total = len(results)
        active = sum(1 for r in results if r["status"] == "active")
        locked = sum(1 for r in results if r["status"] == "locked")
        suspended = sum(1 for r in results if r["status"] == "suspended")
        pw_changed = sum(1 for r in results if r["status"] == "password_changed")
        errors = sum(1 for r in results if r["status"] in ("error", "network_error"))

        return {
            "total": total,
            "active": active,
            "locked": locked,
            "suspended": suspended,
            "password_changed": pw_changed,
            "errors": errors,
            "health_rate": (active / total * 100) if total > 0 else 0,
        }
