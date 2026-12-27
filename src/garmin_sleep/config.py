"""Settings, read once from environment variables."""

import os
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo


@dataclass(frozen=True)
class Config:
    data_dir: Path
    timezone: ZoneInfo
    start_time: time
    extra: timedelta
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
        extra = timedelta(minutes=int(env.get("EXTRA_MINUTES") or 5))
        if not timedelta(minutes=2) <= extra <= timedelta(hours=1):
            # Below two minutes an edit can't be told apart from rounding.
            raise ValueError("EXTRA_MINUTES must be between 2 and 60")
        return cls(
            data_dir=Path(env.get("DATA_DIR") or "data"),
            timezone=ZoneInfo(env.get("TIMEZONE") or "Africa/Johannesburg"),
            start_time=time.fromisoformat(env.get("START_TIME") or "22:30"),
            extra=extra,
            resend_api_key=env.get("RESEND_API_KEY", ""),
            email_from=env.get("EMAIL_FROM", ""),
            email_to=env.get("EMAIL_TO", ""),
        )
