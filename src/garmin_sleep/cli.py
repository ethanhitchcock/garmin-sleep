"""Command line."""

import argparse
import logging
import sys
from datetime import UTC, date, datetime, timedelta
from getpass import getpass

from .config import Config
from .garmin import GarminError, GarminSleep, log_in
from .notify import Mailer
from .report import build_report, describe_window, duration
from .sleep import Night, target_window
from .store import Store, window_from_text, window_to_text
from .watcher import SleepSource, Watcher


def main() -> None:
    parser = argparse.ArgumentParser(prog="garmin-sleep", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("login", help="log in to Garmin and save the session")
    commands.add_parser("test-email", help="send a test email")
    commands.add_parser("watch", help="edit every new night until stopped")
    commands.add_parser("report", help="show the results so far")
    for name, text in (
        ("show", "show one night"),
        ("manual-test", "edit one past night, check it, then put it back"),
        ("restore", "put back the original times of an edited night"),
    ):
        command = commands.add_parser(name, help=text)
        command.add_argument("day", type=date.fromisoformat, help="the day you woke up, YYYY-MM-DD")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        config = Config.from_env()
        store = Store(config.database)
        garmin = GarminSleep(config.token_dir, config.timezone)
        match args.command:
            case "login":
                email = input("Garmin email: ").strip()
                log_in(
                    email,
                    getpass("Garmin password (not saved): "),
                    lambda: input("Code from Garmin: ").strip(),
                    config.token_dir,
                )
                print("Logged in. The session is saved.")
            case "test-email":
                if not Mailer(config).send("Garmin sleep: email works", "Alerts are set up."):
                    sys.exit("The email was not sent.")
                print("Sent.")
            case "watch":
                Watcher(config, garmin, store, Mailer(config)).run_forever()
            case "report":
                print(build_report(store))
            case "show":
                print(_describe(garmin.night(args.day), config))
            case "manual-test":
                if not manual_test(args.day, config, garmin, store):
                    sys.exit(1)
            case "restore":
                restore(args.day, config, garmin, store)
    except (GarminError, ValueError) as e:
        sys.exit(f"Error: {e}")
    except KeyboardInterrupt:
        sys.exit(130)


def manual_test(day: date, config: Config, garmin: SleepSource, store: Store) -> bool:
    """Prove on a past night that an edit works and can be undone. Unlocks the watcher."""
    today = datetime.now(config.timezone).date()
    if day >= today:
        raise ValueError("choose a night before today")
    if store.fact(f"original:{day}") or store.night(day):
        raise ValueError(f"{day} was already edited; run: restore {day}")
    before = garmin.night(day)
    if before is None:
        raise ValueError(f"Garmin has no sleep for {day}")
    if before.sleep_seconds is None:
        raise ValueError(f"Garmin has not worked out the time asleep for {day}")
    target = target_window(before.window, before.sleep_seconds, day, config.goals, config.timezone)
    if target.matches(before.window):
        raise ValueError(f"{day} would not be changed; choose another night")

    print(f"Now:      {_describe(before, config)}")
    print(f"Change to {describe_window(target, config.timezone)}, then put it back.")
    if input("Continue? [y/N] ").strip().lower() != "y":
        print("Nothing was changed.")
        return False

    store.set_fact(f"original:{day}", window_to_text(before.window))
    try:
        garmin.set_window(day, target)
        after = garmin.night(day)
    except GarminError as e:
        print(f"The edit failed: {e}")
        after = None
    print(f"Edited:   {_describe(after, config)}")
    edited = after is not None and after.window.matches(target)

    restored = restore(day, config, garmin, store)
    if edited and restored:
        store.set_fact("starts_on", (today + timedelta(days=1)).isoformat())
        print("PASSED. New nights will be edited from tomorrow morning.")
        return True
    print("FAILED. The watcher stays locked.")
    return False


def restore(day: date, config: Config, garmin: SleepSource, store: Store) -> bool:
    """Put back the original window of a night this tool edited."""
    row = store.night(day)
    saved = store.fact(f"original:{day}")
    original = window_from_text(saved) if saved else (row.original if row else None)
    if original is None:
        raise ValueError(f"no original times are saved for {day}")
    try:
        garmin.set_window(day, original)
        night = garmin.night(day)
    except GarminError as e:
        print(f"Restoring failed: {e}")
        night = None
    if night is None or not night.window.matches(original):
        times = describe_window(original, config.timezone)
        print(f"NOT RESTORED. Try again: restore {day}. Original times: {times}")
        return False
    print(f"Restored: {_describe(night, config)}")
    store.clear_fact(f"original:{day}")
    if row:
        store.cancel_readings(day)
        store.close_night(day, "restored", f"put back on {datetime.now(UTC):%Y-%m-%d}")
    return True


def _describe(night: Night | None, config: Config) -> str:
    if night is None:
        return "no sleep recorded"
    return (
        f"{describe_window(night.window, config.timezone)}, "
        f"asleep {duration(night.sleep_seconds)}, "
        f"deep {duration(night.deep_seconds)}, light {duration(night.light_seconds)}, "
        f"REM {duration(night.rem_seconds)}, awake {duration(night.awake_seconds)}, "
        f"score {night.score if night.score is not None else 'unknown'}"
    )


if __name__ == "__main__":
    main()
