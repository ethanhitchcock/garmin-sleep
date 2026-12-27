"""The only module that talks to Garmin."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from garminconnect import (
    Garmin,
    GarminConnectAuthenticationError,
    GarminConnectConnectionError,
    GarminConnectTooManyRequestsError,
)

from .sleep import Night, Window, parse_night


class GarminError(Exception):
    """Garmin could not be reached or refused the request."""


class LoginNeeded(GarminError):
    """The saved login is missing or no longer accepted."""


class RateLimited(GarminError):
    """Garmin is asking us to slow down."""


@contextmanager
def _translated_errors() -> Iterator[None]:
    try:
        yield
    except GarminConnectAuthenticationError as e:
        raise LoginNeeded(str(e)) from e
    except GarminConnectTooManyRequestsError as e:
        raise RateLimited(str(e)) from e
    except GarminConnectConnectionError as e:
        status = getattr(e.response, "status_code", None)
        if status in (427, 429):
            raise RateLimited(str(e)) from e
        if status == 401:
            raise LoginNeeded(str(e)) from e
        raise GarminError(str(e)) from e
    except OSError as e:  # base class of the network errors of both HTTP libraries
        raise GarminError(f"network error: {type(e).__name__}") from e


class GarminSleep:
    """Reads and edits sleep with the saved login."""

    def __init__(self, token_dir: Path, tz: ZoneInfo) -> None:
        self._token_dir = token_dir
        self._tz = tz
        self._api: Any = None

    def night(self, day: date) -> Night | None:
        with _translated_errors():
            return parse_night(self._connected().get_daily_sleep(day.isoformat()))

    def set_window(self, day: date, window: Window) -> None:
        with _translated_errors():
            try:
                self._connected().set_sleep_window(
                    day.isoformat(),
                    window.start.astimezone(self._tz),
                    window.end.astimezone(self._tz),
                )
            except ValueError as e:
                raise GarminError(f"edit refused before sending: {e}") from e

    def forget_session(self) -> None:
        """Load the saved login from disk again on the next call."""
        self._api = None

    def _connected(self) -> Any:
        if self._api is None:
            if not (self._token_dir / "garmin_tokens.json").exists():
                raise LoginNeeded("no saved Garmin login; run the login command first")
            api = Garmin()
            api.login(str(self._token_dir))
            self._api = api
        return self._api


def log_in(email: str, password: str, ask_mfa: Callable[[], str], token_dir: Path) -> None:
    """Log in with a password and save the resulting tokens. The password is not kept."""
    with _translated_errors():
        api = Garmin(email, password, prompt_mfa=ask_mfa)
        api.login()
        api.client.dump(str(token_dir))
