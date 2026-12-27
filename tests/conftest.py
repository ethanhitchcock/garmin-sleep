from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from garmin_sleep.config import Config
from garmin_sleep.sleep import Night, Window
from garmin_sleep.store import Store

TZ = ZoneInfo("Africa/Johannesburg")
DAY = date(2027, 1, 12)


def at(text: str, day: date = DAY) -> datetime:
    """A local clock time on ``day``, or on the evening before when it is after noon."""
    clock = time.fromisoformat(text)
    return datetime.combine(day, clock, TZ).astimezone(UTC)


def slept(start: str, end: str, day: date = DAY) -> Night:
    begin = at(start, day)
    if begin > at(end, day):
        begin -= timedelta(days=1)
    window = Window(begin, at(end, day))
    seconds = int(window.length.total_seconds())
    return Night(window, seconds - 600, 3600, seconds - 9600, 5400, 600, 80)


class FakeGarmin:
    """Behaves like Garmin: keeps one night per day and applies edits."""

    def __init__(self) -> None:
        self.nights: dict[date, Night] = {}
        self.writes: list[tuple[date, Window]] = []
        self.read_error: Exception | None = None
        self.write_error: Exception | None = None
        self.write_lands = True
        self.extra_sleep: list[int] = []  # minutes Garmin adds to the next edits
        self.sessions_forgotten = 0

    def night(self, day: date) -> Night | None:
        if self.read_error:
            raise self.read_error
        return self.nights.get(day)

    def set_window(self, day: date, window: Window) -> None:
        self.writes.append((day, window))
        if self.write_lands:
            seconds = int(window.length.total_seconds()) - 600
            if self.extra_sleep:
                seconds += self.extra_sleep.pop(0) * 60
            self.nights[day] = Night(window, seconds, 3600, seconds - 9000, 5400, 600, 81)
        if self.write_error:
            raise self.write_error

    def forget_session(self) -> None:
        self.sessions_forgotten += 1


class FakeMailer:
    def __init__(self) -> None:
        self.subjects: list[str] = []
        self.bodies: list[str] = []

    def send(self, subject: str, body: str) -> bool:
        self.subjects.append(subject.removeprefix("Garmin sleep: "))
        self.bodies.append(body)
        return True


@pytest.fixture
def config(tmp_path: Path) -> Config:
    return Config.from_env({"DATA_DIR": str(tmp_path)})


@pytest.fixture
def store(config: Config) -> Store:
    return Store(config.database)


@pytest.fixture
def garmin() -> FakeGarmin:
    return FakeGarmin()


@pytest.fixture
def mailer() -> FakeMailer:
    return FakeMailer()
