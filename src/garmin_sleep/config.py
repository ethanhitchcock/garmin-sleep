"""Settings, read once from environment variables."""

import os
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from .sleep import Goals


@dataclass(frozen=True)
class Config:
    data_dir: Path
    timezone: ZoneInfo
    goals: Goals
    resend_api_key: str
    email_from: str
    email_to: str

    # How the watcher runs.
    poll_every: timedelta = timedelta(minutes=5)
    window_opens: time = time(4, 0)
    window_closes: time = time(11, 0)
    shortest_night: timedelta = timedelta(hours=3)
    max_attempts: int = 3

    @property
    def token_dir(self) -> Path:
        return self.data_dir / "tokens"

    @property
    def database(self) -> Path:
        return self.data_dir / "nights.sqlite3"

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ) -> "Config":
        tz = ZoneInfo(env.get("TIMEZONE") or "Africa/Johannesburg")
        goals = Goals(
            bed_from=time.fromisoformat(env.get("BEDTIME_FROM") or "22:00"),
            bed_to=time.fromisoformat(env.get("BEDTIME_TO") or "23:00"),
            sleep_min=timedelta(hours=float(env.get("SLEEP_HOURS_MIN") or 7)),
            sleep_max=timedelta(hours=float(env.get("SLEEP_HOURS_MAX") or 8)),
        )
        bed_from, bed_to = goals.bedtimes(date(2027, 1, 1), tz)
        if bed_from >= bed_to:
            raise ValueError("BEDTIME_FROM must be earlier than BEDTIME_TO")
        if not timedelta(0) < goals.sleep_min < goals.sleep_max:
            raise ValueError("SLEEP_HOURS_MIN must be above 0 and below SLEEP_HOURS_MAX")
        return cls(
            data_dir=Path(env.get("DATA_DIR") or "data"),
            timezone=tz,
            goals=goals,
            resend_api_key=env.get("RESEND_API_KEY", ""),
            email_from=env.get("EMAIL_FROM", ""),
            email_to=env.get("EMAIL_TO", ""),
        )
