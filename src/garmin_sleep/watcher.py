"""Notice each new night, edit it once, then check whether the edit lasts."""

import logging
import time as clock
from datetime import UTC, date, datetime, timedelta
from typing import Protocol

from .config import Config
from .garmin import GarminError, LoginNeeded, RateLimited
from .report import describe_window, duration
from .sleep import Night, Window, target_window
from .store import OPEN, NightRow, Store, window_from_text, window_to_text

log = logging.getLogger(__name__)

LATER_READINGS = {
    "15 min": timedelta(minutes=15),
    "1 hour": timedelta(hours=1),
    "6 hours": timedelta(hours=6),
    "24 hours": timedelta(hours=24),
}


class SleepSource(Protocol):
    def night(self, day: date) -> Night | None: ...
    def set_window(self, day: date, window: Window) -> None: ...
    def forget_session(self) -> None: ...


class Sender(Protocol):
    def send(self, subject: str, body: str) -> bool: ...


class Watcher:
    def __init__(self, config: Config, garmin: SleepSource, store: Store, mailer: Sender) -> None:
        self._config = config
        self._garmin = garmin
        self._store = store
        self._mailer = mailer
        self._failures = 0  # in a row
        self._alerted: set[str] = set()

    def run_forever(self) -> None:
        log.info("Watching for sleep")
        while True:
            wait = self.step(datetime.now(UTC))
            clock.sleep(wait.total_seconds())

    def step(self, now: datetime) -> timedelta:
        """Do whatever is due, and return how long to wait before the next step."""
        try:
            self.tick(now)
        except LoginNeeded as e:
            # The first failure may only mean the session in memory is stale, so the
            # saved login is loaded again before anyone is asked to do anything.
            self._garmin.forget_session()
            return self._failed(now, "login", e, alert_after=2, wait=timedelta(minutes=5))
        except RateLimited as e:
            wait = min(timedelta(minutes=30) * 2**self._failures, timedelta(hours=4))
            return self._failed(now, "rate limit", e, alert_after=1, wait=wait)
        except GarminError as e:
            return self._failed(now, "connection", e, alert_after=3, wait=self._config.poll_every)
        except Exception as e:
            log.exception("Unexpected error")
            return self._failed(now, "unexpected", e, alert_after=1, wait=timedelta(minutes=30))
        if self._alerted:
            self._mailer.send("Garmin sleep: working again", "The last check succeeded.")
        self._failures = 0
        self._alerted.clear()
        return self._config.poll_every

    def _failed(
        self, now: datetime, kind: str, error: Exception, alert_after: int, wait: timedelta
    ) -> timedelta:
        self._failures += 1
        self._store.add_error(now, kind, str(error))
        log.error("%s problem (%d in a row): %s", kind, self._failures, error)
        if self._failures >= alert_after and kind not in self._alerted:
            fix = (
                "\n\nLog in again on the server:\n"
                "docker compose stop\ndocker compose run --rm app login\ndocker compose up -d"
                if kind == "login"
                else ""
            )
            self._mailer.send(f"Garmin sleep: {kind} problem", f"{error}{fix}")
            self._alerted.add(kind)
        if kind == "login" and kind in self._alerted:
            wait = timedelta(hours=1)
        return wait

    def tick(self, now: datetime) -> None:
        starts = self._store.fact("starts_on")
        if starts is None:
            log.info("Waiting: the manual test has not passed yet")
            return
        self._take_due_readings(now)

        today = now.astimezone(self._config.timezone).date()
        for row in self._store.nights():
            if row.day < today and row.status in OPEN:
                self._close(row.day, *_unfinished(row))
        if today >= date.fromisoformat(starts):
            self._watch(today, now)

    # Editing

    def _watch(self, day: date, now: datetime) -> None:
        config = self._config
        time_of_day = now.astimezone(config.timezone).time()
        row = self._store.night(day)
        if row is None:
            if not config.window_opens <= time_of_day < config.window_closes:
                return
            self._store.add_night(day)
            row = self._row(day)
        if row.status not in OPEN:
            return
        if row.status == "waiting" and time_of_day >= config.window_closes:
            self._close(day, "missed", f"no sleep appeared by {config.window_closes:%H:%M}")
            return

        night = self._garmin.night(day)
        if night is None:
            return
        if row.status == "editing":
            self._resume_edit(row, night, now)
            return
        if (
            row.original is None
            or not row.original.matches(night.window)
            or row.original_sleep_seconds != night.sleep_seconds
        ):
            log.info("%s: Garmin has %s", day, describe_window(night.window, config.timezone))
            self._store.record_original(day, night, now)
            row = self._row(day)
        self._edit_when_ready(row, now)

    def _edit_when_ready(self, row: NightRow, now: datetime) -> None:
        config = self._config
        assert row.original
        if row.original.length < config.shortest_night:
            return  # probably only part of the night so far
        if row.original_sleep_seconds is None:
            return  # Garmin is still working out the time asleep
        try:
            target = target_window(
                row.original, row.original_sleep_seconds, row.day, config.goals, config.timezone
            )
        except ValueError as e:
            self._close(row.day, "skipped", str(e))
            return
        if target.matches(row.original):
            window = describe_window(row.original, config.timezone)
            asleep = duration(row.original_sleep_seconds)
            self._close(row.day, "kept", f"{window}, asleep {asleep}: it already meets both goals")
            return
        if target.end > now:
            log.info("%s: waiting, the new wake time is still in the future", row.day)
            return
        self._attempt(row, target, now)

    def _attempt(self, row: NightRow, target: Window, now: datetime) -> None:
        # Saved before sending: if we crash here, the next tick finds out what happened.
        self._store.begin_attempt(row.day, target)
        self._garmin.set_window(row.day, target)
        night = self._garmin.night(row.day)
        if night and night.window.matches(target):
            self._landed(row.day, night, now)

    def _landed(self, day: date, night: Night, now: datetime) -> None:
        """The edit is in place. Correct it if Garmin's time asleep is not what was expected."""
        row = self._row(day)
        target = self._correction(row, night, now)
        if target is None:
            self._store.clear_fact(f"previous:{day}")
            self._finish(row, night, now)
            return
        log.info("%s: asleep %s, correcting", day, duration(night.sleep_seconds))
        self._store.set_fact(f"previous:{day}", window_to_text(night.window))
        self._attempt(row, target, now)

    def _correction(self, row: NightRow, night: Night, now: datetime) -> Window | None:
        """A better window, worked out from what Garmin has now. None when there isn't one.

        Cutting the end of a night can remove time awake, which leaves more sleep than expected.
        """
        config = self._config
        if night.sleep_seconds is None or row.attempts >= config.max_attempts:
            return None
        if not config.goals.missed(night.window, night.sleep_seconds, row.day, config.timezone):
            return None
        try:
            target = target_window(
                night.window, night.sleep_seconds, row.day, config.goals, config.timezone
            )
        except ValueError:
            return None
        return None if target.matches(night.window) or target.end > now else target

    def _resume_edit(self, row: NightRow, night: Night, now: datetime) -> None:
        """An edit was sent but not confirmed. Look at what Garmin has now."""
        assert row.original and row.target
        saved = self._store.fact(f"previous:{row.day}")
        before = window_from_text(saved) if saved else row.original
        if night.window.matches(row.target):
            self._landed(row.day, night, now)
        elif not night.window.matches(before):
            window = describe_window(night.window, self._config.timezone)
            self._close(row.day, "failed", f"Garmin has an unexpected window: {window}")
        elif row.attempts < self._config.max_attempts:
            self._attempt(row, row.target, now)
        else:
            self._close(row.day, "failed", f"no effect after {row.attempts} attempts")

    def _finish(self, row: NightRow, night: Night, now: datetime) -> None:
        assert row.original
        self._store.finish_edit(row.day, night, now, LATER_READINGS)
        tz = self._config.timezone
        missed = self._config.goals.missed(night.window, night.sleep_seconds, row.day, tz)
        self._mailer.send(
            f"Garmin sleep: {row.day} edited",
            f"Before: {describe_window(row.original, tz)}, "
            f"asleep {duration(row.original_sleep_seconds)}\n"
            f"After: {describe_window(night.window, tz)}, "
            f"asleep {duration(night.sleep_seconds)}\n"
            f"Goals missed: {', '.join(missed) or 'none'}\n",
        )

    def _close(self, day: date, status: str, note: str) -> None:
        log.info("%s: %s, %s", day, status, note)
        self._store.close_night(day, status, note)
        self._mailer.send(f"Garmin sleep: {day} {status}", note)

    def _row(self, day: date) -> NightRow:
        row = self._store.night(day)
        assert row
        return row

    # Checking

    def _take_due_readings(self, now: datetime) -> None:
        for reading in self._store.due_readings(now):
            row = self._row(reading.day)
            night = self._garmin.night(reading.day)
            outcome = _outcome(row, night)
            already_reported = any(
                r.day == reading.day and r.outcome not in (None, "held")
                for r in self._store.readings()
            )
            self._store.save_reading(reading.day, reading.label, outcome, night, now)
            log.info("%s: after %s the edit is %s", reading.day, reading.label, outcome)
            if outcome != "held" and not already_reported:
                has = describe_window(night.window, self._config.timezone) if night else "no sleep"
                self._mailer.send(
                    f"Garmin sleep: {reading.day} edit {outcome}",
                    f"Found at the {reading.label} check. Garmin now has {has}.",
                )


def _outcome(row: NightRow, night: Night | None) -> str:
    assert row.original and row.target
    if night is None:
        return "missing"
    if night.window.matches(row.target):
        return "held"
    return "reverted" if night.window.matches(row.original) else "changed"


def _unfinished(row: NightRow) -> tuple[str, str]:
    if row.status == "waiting":
        return "missed", "no sleep was seen that day"
    if row.status == "editing":
        return "failed", "an edit was sent but never confirmed"
    return "skipped", "the night never became ready to edit"
