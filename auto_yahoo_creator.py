"""
Yahoo Creator Pro - Entry Point

Slim orchestrator that mirrors auto_gmail_creator.py but drives the Yahoo
signup flow (core/yahoo_runner.py) with HeroSMS as the SMS provider.

Run:  python auto_yahoo_creator.py
"""
import os
import sys
import random
import time
import logging

if sys.platform == 'win32':
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        kernel32.SetConsoleCP(65001)
        kernel32.SetConsoleOutputCP(65001)
    except Exception:
        pass
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    except (AttributeError, OSError):
        pass
    try:
        sys.stderr.reconfigure(encoding='utf-8', errors='replace')
    except (AttributeError, OSError):
        pass

    try:
        from asyncio.proactor_events import _ProactorBasePipeTransport

        def _silence_proactor():
            def safe_del(self, _orig=getattr(_ProactorBasePipeTransport, '__del__', None)):
                try:
                    if getattr(self, '_sock', None) is None:
                        return
                    if _orig:
                        _orig(self)
                except Exception:
                    pass
            _ProactorBasePipeTransport.__del__ = safe_del
        _silence_proactor()
    except ImportError:
        pass

from rich.panel import Panel
from rich.prompt import Prompt

from config.settings import Config
from config.yahoo import YahooConfig
from core.ui import (
    console, THEME, show_banner, show_menu, get_menu_choice,
    ask_num_accounts, get_progress_context,
    show_dashboard, show_settings, show_accounts, show_session_summary,
    print_success, print_error, print_warning, print_info,
)
from core.account_manager import account_manager
from core.database import DatabaseManager
from core.proxy_manager import proxy_manager
from core.retry_engine import retry_engine

PROVIDER = "yahoo"


def setup_logging():
    if not Config.ENABLE_LOGGING:
        return
    try:
        log_dir = os.path.dirname(Config.LOG_FILE)
        if log_dir and not os.path.exists(log_dir):
            os.makedirs(log_dir, exist_ok=True)
        log_levels = {"DEBUG": logging.DEBUG, "INFO": logging.INFO,
                      "WARNING": logging.WARNING, "ERROR": logging.ERROR}
        logging.basicConfig(
            filename=Config.LOG_FILE,
            level=log_levels.get(Config.LOG_LEVEL, logging.INFO),
            format='%(asctime)s - %(levelname)s - %(message)s',
            datefmt='%Y-%m-%d %H:%M:%S',
        )
    except Exception:
        pass


def _generate_username():
    """Build a Yahoo-shaped local part: firstname.lastname1234."""
    from core.selenium_runner import generate_name
    name = generate_name()
    parts = name.split()
    first = parts[0].lower() if parts else "user"
    last = parts[-1].lower() if len(parts) > 1 else "mail"

    # Yahoo rejects addresses that look like e-mail addresses or that are
    # shorter than 4 characters.
    local = f"{first}.{last}{random.randint(100, 9999)}"
    local = "".join(ch for ch in local if ch.isalnum() or ch in "._-").strip("._-")
    if len(local) < YahooConfig.USERNAME_MIN_LEN:
        local = (local + str(random.randint(1000, 9999)))[:YahooConfig.USERNAME_MAX_LEN]
    return local[:YahooConfig.USERNAME_MAX_LEN], parts


def _generate_password():
    """Yahoo wants 8-40 chars with at least one letter and one digit."""
    from core.selenium_runner import generate_password
    password = generate_password(14)
    if not any(ch.isalpha() for ch in password) or not any(ch.isdigit() for ch in password):
        password += "a7"
    return password


def run_creation_flow(num_accounts, use_sms_api=True, domain=None):
    """Create `num_accounts` Yahoo accounts with proxy rotation."""
    from core.yahoo_runner import run_yahoo_flow

    domain = domain or getattr(Config, "YAHOO_DOMAIN", YahooConfig.DEFAULT_DOMAIN)
    successes = 0
    failures = 0
    start_time = time.time()

    with get_progress_context() as progress:
        overall = progress.add_task(f"[{THEME['success']}]Overall Progress", total=num_accounts)
        current = progress.add_task(f"[{THEME['primary']}]Current Account", total=100)

        for i in range(num_accounts):
            username, name_parts = _generate_username()
            first_name = name_parts[0] if name_parts else "User"
            last_name = name_parts[-1] if len(name_parts) > 1 else "User"
            password = Config.YOUR_PASSWORD or _generate_password()

            progress.update(current, completed=5,
                            description=f"[{THEME['primary']}]Account {i+1}/{num_accounts}...[/]")

            proxy = proxy_manager.get_best() or proxy_manager.get_next()
            success = False
            err = ""

            max_retries = 2 if proxy_manager.count > 1 else 1
            for attempt in range(max_retries):
                if attempt > 0:
                    old_proxy = proxy
                    if old_proxy:
                        proxy_manager.mark_failure(old_proxy, fatal=True)
                    proxy = proxy_manager.get_next()
                    if proxy == old_proxy:
                        proxy = proxy_manager.get_random()
                    username, name_parts = _generate_username()
                    first_name = name_parts[0] if name_parts else "User"
                    last_name = name_parts[-1] if len(name_parts) > 1 else "User"
                    if not Config.YOUR_PASSWORD:
                        password = _generate_password()
                    print_warning(f"Retrying with {'new proxy' if proxy else 'no proxy'} "
                                  f"(attempt {attempt + 1})...")
                    progress.update(current, completed=5,
                                    description=f"[{THEME['warning']}]Retry {attempt+1} — "
                                                f"Account {i+1}...[/]")
                    time.sleep(random.randint(5, 15))

                try:
                    success, err = run_yahoo_flow(
                        i, num_accounts, username, first_name, last_name,
                        password, progress, current, proxy,
                        use_sms_api=use_sms_api, domain=domain,
                    )
                except Exception as e:
                    print_error(f"Account {i+1} error: {e}")
                    err = str(e)

                if success:
                    break

            if success:
                successes += 1
                print_success(f"Account {i+1}/{num_accounts}: {username}@{domain} CREATED")
                if proxy:
                    proxy_manager.mark_success(proxy)
            else:
                failures += 1
                print_error(f"Account {i+1}/{num_accounts}: {username}@{domain} FAILED ({err})")
                if proxy:
                    proxy_manager.mark_failure(proxy)

            progress.update(overall, advance=1)
            progress.update(current, completed=0)

            try:
                from core.session_resume import session_manager
                session_manager.save_state(
                    batch_config={"num_accounts": num_accounts, "provider": PROVIDER,
                                  "use_sms_api": use_sms_api},
                    completed_indices=list(range(i + 1)),
                    results={"successes": successes, "failures": failures},
                )
            except Exception:
                pass

            if i < num_accounts - 1:
                time.sleep(getattr(Config, 'DELAY_BETWEEN_ACCOUNTS', 30))

    duration = time.time() - start_time
    show_session_summary(num_accounts, successes, failures, duration)

    try:
        db = DatabaseManager()
        db.save_session_stats(
            total_attempts=num_accounts, successes=successes, failures=failures,
            strategies_used={"yahoo": num_accounts}, errors={},
            duration_seconds=duration,
        )
    except Exception:
        pass

    try:
        from core.telegram_notifier import notifier
        notifier.notify_batch_complete(num_accounts, successes, failures, duration)
    except Exception:
        pass

    try:
        from core.session_resume import session_manager
        session_manager.clear_state()
    except Exception:
        pass


def handle_proxy_test():
    print_info("Testing proxy connectivity...")
    try:
        from core.trust_builder import network_trust_check
        info = network_trust_check()
        if info:
            if info.get("is_datacenter"):
                print_warning(f"Datacenter IP: {info.get('ip')} "
                              f"({info.get('city')}, {info.get('country')}) — use a residential proxy")
            else:
                print_success(f"IP: {info.get('ip')} ({info.get('city')}, {info.get('country')})")
        else:
            print_warning("Could not determine IP info")
    except Exception:
        pass

    results = proxy_manager.check_all_health()
    total = results['healthy'] + results['unhealthy']
    print_info(f"Proxy health: {results['healthy']}/{total} proxies healthy")


def handle_export(choice):
    if choice == "1":
        path = account_manager.export_csv()
        print_success(f"Exported to {path}")
    elif choice == "2":
        path = account_manager.export_json()
        print_success(f"Exported to {path}")
    elif choice == "3":
        path = account_manager.export_txt()
        print_success(f"Exported to {path}")


def handle_hero_sms_status():
    """Show the HeroSMS balance and the live per-country price table."""
    import asyncio

    async def _show():
        from services import hero_sms
        balance = await hero_sms.get_balance()
        if balance is None:
            print_error("Could not read the HeroSMS balance — check HERO_SMS_API_KEY")
            return
        print_success(f"HeroSMS balance: ${balance:.2f}")

        prices = await hero_sms.get_prices(service=Config.HERO_SMS_SERVICE)
        if not prices:
            print_warning("No price table returned for service "
                          f"'{Config.HERO_SMS_SERVICE}'")
            return

        rows = sorted(
            [(cid, info) for cid, info in prices.items()
             if info.get("cost") is not None and info.get("count")],
            key=lambda kv: kv[1]["cost"],
        )
        if not rows:
            print_warning("No country currently has stock for this service")
            return

        from rich.table import Table
        table = Table(title=f"HeroSMS price list — service '{Config.HERO_SMS_SERVICE}'",
                      border_style=THEME["primary"])
        table.add_column("Country ID", style=THEME["primary"])
        table.add_column("Country", style=THEME["secondary"])
        table.add_column("Price", style=THEME["success"])
        table.add_column("Stock", style=THEME["accent"])
        for cid, info in rows[:20]:
            table.add_row(str(cid), hero_sms.country_name_for_id(cid),
                          f"${info['cost']:.4f}", str(info["count"]))
        console.print(table)
        print_info("Leave HERO_SMS_COUNTRY empty to always rent from the "
                   "cheapest country with stock.")

    try:
        asyncio.run(_show())
    except Exception as e:
        print_error(f"HeroSMS status failed: {e}")


def main():
    setup_logging()
    os.makedirs("data", exist_ok=True)

    try:
        from core.config_validator import print_validation_report
        print_validation_report(console, THEME)
    except Exception:
        pass

    db = DatabaseManager()
    try:
        migrated = db.run_migration()
        if migrated > 0:
            print_info(f"Migrated {migrated} accounts to SQLite")
    except Exception:
        pass

    engine_name = "PLAYWRIGHT"

    try:
        while True:
            show_banner(provider=PROVIDER)
            show_menu(engine_name=engine_name, provider=PROVIDER)
            choice = get_menu_choice(choices=["0", "1", "2", "3", "4", "5", "6", "7", "8", "9", "10"])

            if choice == "1":
                num = ask_num_accounts()
                console.print(Panel(
                    f"[{THEME['success']}]YAHOO CREATION[/]\n"
                    f"[{THEME['primary']}]Provider:[/] {Config.HERO_SMS_BASE_URL}\n"
                    f"[{THEME['primary']}]Service code:[/] {Config.HERO_SMS_SERVICE} (Yahoo)\n"
                    f"[{THEME['primary']}]Domain:[/] {getattr(Config, 'YAHOO_DOMAIN', 'yahoo.com')}\n\n"
                    f"[{THEME['warning']}]Accounts: {num}[/]",
                    border_style=THEME["success"],
                    title="SINGLE / BATCH",
                ))
                run_creation_flow(num, use_sms_api=True)

            elif choice == "2":
                num = ask_num_accounts()
                console.print(Panel(
                    f"[{THEME['secondary']}]BATCH MODE[/]\n"
                    f"[{THEME['primary']}]Proxy rotation + fingerprint rotation between accounts[/]\n\n"
                    f"[{THEME['warning']}]Accounts: {num}[/]",
                    border_style=THEME["secondary"],
                    title="BATCH CREATE",
                ))
                run_creation_flow(num, use_sms_api=True)

            elif choice == "3":
                try:
                    from core.session_resume import session_manager
                    if not session_manager.has_saved_session():
                        print_warning("No saved session found to resume")
                    else:
                        state = session_manager.load_state()
                        if state:
                            cfg = state.get("batch_config", {})
                            prev = state.get("results", {})
                            console.print(Panel(
                                f"[{THEME['primary']}]Saved at: {state.get('saved_at', 'Unknown')}[/]\n"
                                f"Total accounts: {cfg.get('num_accounts', 0)}\n"
                                f"Completed: {len(state.get('completed_indices', []))}\n"
                                f"Previous successes: {prev.get('successes', 0)} | "
                                f"failures: {prev.get('failures', 0)}",
                                title="Saved Session",
                                border_style=THEME["warning"],
                            ))
                            confirm = Prompt.ask(f"[{THEME['primary']}]Resume?[/]",
                                                 choices=["y", "n"], default="y")
                            if confirm == "y":
                                run_creation_flow(cfg.get("num_accounts", 1),
                                                  use_sms_api=cfg.get("use_sms_api", True))
                except Exception as e:
                    print_error(f"Resume failed: {e}")

            elif choice == "4":
                stats = account_manager.get_stats()
                retry_stats = retry_engine.get_stats()
                proxy_stats = proxy_manager.get_stats()
                show_dashboard(stats, retry_stats, proxy_stats)

            elif choice == "5":
                show_settings()

            elif choice == "6":
                accounts = account_manager.get_all()
                export_choice = show_accounts(accounts)
                if export_choice and export_choice != "0":
                    handle_export(export_choice)

            elif choice == "7":
                handle_proxy_test()
                input("\nPress Enter to continue...")

            elif choice == "8":
                handle_hero_sms_status()
                input("\nPress Enter to continue...")

            elif choice == "9":
                accounts = account_manager.get_all()
                if not accounts:
                    print_warning("No accounts found to check")
                else:
                    from core.health_checker import AccountHealthChecker
                    print_info(f"Checking health of {len(accounts)} accounts via IMAP...")
                    results = AccountHealthChecker.check_all(accounts)
                    summary = AccountHealthChecker.get_summary(results)
                    console.print(Panel(
                        f"[{THEME['success']}]Active: {summary['active']}[/]\n"
                        f"[{THEME['warning']}]Locked: {summary['locked']}[/]\n"
                        f"[{THEME['error']}]Suspended: {summary['suspended']}[/]\n"
                        f"Password Changed: {summary['password_changed']}\n"
                        f"Errors: {summary['errors']}\n"
                        f"\n[bold]Health Rate: {summary['health_rate']:.1f}%[/]",
                        title=f"Health Check Results ({summary['total']} accounts)",
                        border_style=THEME["primary"],
                    ))
                input("\nPress Enter to continue...")

            elif choice == "10":
                try:
                    from core.telegram_notifier import notifier
                    if not notifier.enabled:
                        print_warning("Telegram not configured. Set TELEGRAM_BOT_TOKEN "
                                      "and TELEGRAM_CHAT_ID in .env")
                    else:
                        ok, msg = notifier.test_connection()
                        if ok:
                            print_success(f"Telegram connected: {msg}")
                            notifier.send("Yahoo Creator Pro: test notification")
                            print_success("Test message sent!")
                        else:
                            print_error(f"Telegram connection failed: {msg}")
                except Exception as e:
                    print_error(f"Telegram error: {e}")

            elif choice == "0":
                console.print(f"\n[{THEME['primary']}]{'='*60}[/]")
                console.print(f"[bold bright_white]  YAHOO GENESIS[/] [{THEME['secondary']}]v{THEME['version']}[/] "
                              f"[{THEME['primary']}]| Shutting Down...[/]")
                console.print(f"[{THEME['primary']}]{'='*60}[/]\n")
                break

            try:
                Prompt.ask(f"\n[{THEME['primary']}]Press Enter to continue...[/]", default="")
            except Exception:
                pass

    except KeyboardInterrupt:
        console.print(f"\n[{THEME['warning']}]Process interrupted by user.[/]")
    except Exception as e:
        console.print(f"\n[{THEME['error']}]Fatal error: {e}[/]")

    console.print(f"\n[{THEME['primary']}]{'='*74}[/]")
    console.print(f"[bold bright_white]  YAHOO GENESIS[/] [{THEME['secondary']}]v{THEME['version']}[/] "
                  f"[{THEME['primary']}]|[/] [dim]Built on[/] [bold bright_white]Phantom Core[/]")
    console.print(f"[{THEME['primary']}]{'='*74}[/]\n")


if __name__ == "__main__":
    main()
