"""A night of sleep, and the rule that decides its new window."""

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

# Garmin may round timestamps, so windows this close count as the same.
TOLERANCE = timedelta(seconds=60)
# How far inside a sleep limit to land when the wake time has to move.
MARGIN = timedelta(minutes=5)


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
class Goals:
    """Fall asleep between two clock times, and sleep for between two durations."""

    bed_from: time
    bed_to: time
    sleep_min: timedelta
    sleep_max: timedelta

    def bedtimes(self, wake_day: date, tz: ZoneInfo) -> tuple[datetime, datetime]:
        """The earliest and latest bedtime for the night that ends on ``wake_day``."""

        def at(clock: time) -> datetime:
            evening = wake_day if clock < time(12) else wake_day - timedelta(days=1)
            return datetime.combine(evening, clock, tz).astimezone(UTC)

        return at(self.bed_from), at(self.bed_to)

    def missed(
        self, window: Window, sleep_seconds: int | None, wake_day: date, tz: ZoneInfo
    ) -> list[str]:
        """Which goals a night misses. Empty when it meets both."""
        bed_from, bed_to = self.bedtimes(wake_day, tz)
        missed = []
        if not bed_from <= window.start <= bed_to:
            missed.append("bedtime")
        if sleep_seconds is None or not (
            self.sleep_min <= timedelta(seconds=sleep_seconds) <= self.sleep_max
        ):
            missed.append("time asleep")
        return missed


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
    original: Window, sleep_seconds: int, wake_day: date, goals: Goals, tz: ZoneInfo
) -> Window:
    """Move the start so the night meets both goals, and the wake time only if that can't.

    Garmin changes time asleep by as much as the night's length changes, so the time not
    slept is taken as fixed. Returns the original when it already meets both goals. When no
    start can meet both, the wake time moves just far enough to reach the nearer sleep limit.
    """
    if original.end.astimezone(tz).date() != wake_day:
        raise ValueError(f"the night does not end on {wake_day}")
    not_slept = original.length - timedelta(seconds=sleep_seconds)
    bed_from, bed_to = goals.bedtimes(wake_day, tz)
    earliest = original.end - not_slept - goals.sleep_max
    latest = original.end - not_slept - goals.sleep_min

    low, high = max(bed_from, earliest), min(bed_to, latest)
    if low <= original.start <= high:
        return original
    if low <= high:
        start = low + (high - low) / 2  # the middle leaves the most room on both sides
        end = original.end
    else:
        margin = min(MARGIN, (goals.sleep_max - goals.sleep_min) / 2)
        if latest < bed_from:  # woke too early, so wake later
            start, asleep = bed_from, goals.sleep_min + margin
        else:  # woke too late, so wake earlier
            start, asleep = bed_to, goals.sleep_max - margin
        end = (start + not_slept + asleep).replace(second=0, microsecond=0)
        if end.astimezone(tz).date() != wake_day:
            raise ValueError(f"the new window would not end on {wake_day}")
    target = Window(start.replace(second=0, microsecond=0), end)
    if not timedelta(0) < target.length < timedelta(hours=24):
        raise ValueError("the new window would not be a valid night")
    return target


def _from_ms(value: int) -> datetime:
    return datetime.fromtimestamp(value / 1000, UTC)
