"""A night of sleep, and the rule that decides its new window."""

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

# Garmin may round timestamps, so windows this close count as the same.
TOLERANCE = timedelta(seconds=60)


@dataclass(frozen=True)
class Window:
    start: datetime
    end: datetime

    @property
    def length(self) -> timedelta:
        return self.end - self.start

    def matches(self, other: "Window") -> bool:
        return abs(self.start - other.start) <= TOLERANCE and abs(self.end - other.end) <= TOLERANCE


@dataclass(frozen=True)
class Night:
    window: Window
    # Time asleep, which leaves out time awake. None when Garmin has not worked it out.
    sleep_seconds: int | None
    deep_seconds: int | None
    light_seconds: int | None
    rem_seconds: int | None
    awake_seconds: int | None
    score: int | None


def parse_night(payload: Any) -> Night | None:
    """Read Garmin's daily sleep payload. None means there is no sleep for that day yet."""
    dto = payload.get("dailySleepDTO") if isinstance(payload, dict) else None
    if not isinstance(dto, dict):
        return None
    start, end = dto.get("sleepStartTimestampGMT"), dto.get("sleepEndTimestampGMT")
    if not start or not end:
        return None
    overall = (dto.get("sleepScores") or {}).get("overall") or {}
    return Night(
        window=Window(_from_ms(start), _from_ms(end)),
        sleep_seconds=dto.get("sleepTimeSeconds"),
        deep_seconds=dto.get("deepSleepSeconds"),
        light_seconds=dto.get("lightSleepSeconds"),
        rem_seconds=dto.get("remSleepSeconds"),
        awake_seconds=dto.get("awakeSleepSeconds"),
        score=overall.get("value"),
    )


def target_window(
    original: Window, wake_day: date, start_time: time, extra: timedelta, tz: ZoneInfo
) -> Window:
    """Start at the fixed bedtime, never cut off the real wake time, add at least ``extra``.

    Moving the start usually adds enough time by itself, and then the wake time stays as it
    was. Otherwise the end moves later to make up the rest. Always worked out from the
    original window, so repeating it never adds more time.
    """
    evening = wake_day if start_time < time(12) else wake_day - timedelta(days=1)
    start = datetime.combine(evening, start_time, tz).astimezone(UTC)
    target = Window(start, max(original.end, start + original.length + extra))
    if target.end.astimezone(tz).date() != wake_day:
        raise ValueError(f"the new window would not end on {wake_day}")
    if target.length >= timedelta(hours=24):
        raise ValueError("the new window would be 24 hours or longer")
    return target


def _from_ms(value: int) -> datetime:
    return datetime.fromtimestamp(value / 1000, UTC)
