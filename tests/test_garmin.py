"""Runs the real library with only its network calls replaced."""

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from conftest import DAY, TZ, at, slept
from garminconnect import Garmin, GarminConnectAuthenticationError, GarminConnectConnectionError

from garmin_sleep.garmin import GarminError, GarminSleep, LoginNeeded, RateLimited


def ms(text: str) -> int:
    return int(at(text).timestamp() * 1000)


@pytest.fixture
def api() -> Any:
    api = Garmin()
    api.time_zone = "Africa/Johannesburg"
    return api


@pytest.fixture
def garmin(api: Any, tmp_path: Path) -> GarminSleep:
    garmin = GarminSleep(tmp_path, TZ)
    garmin._api = api
    return garmin


def test_edit_sends_the_new_window(
    api: Any, garmin: GarminSleep, monkeypatch: pytest.MonkeyPatch
) -> None:
    record = {"id": ms("00:15"), "calendarDate": str(DAY), "somethingElse": "kept"}
    sent: list[tuple[str, Any]] = []
    monkeypatch.setattr(api.client, "connectapi", lambda path, **_: record)
    monkeypatch.setattr(api.client, "put", lambda _, path, json: sent.append((path, json)))

    window = slept("22:30", "06:05").window
    garmin.set_window(DAY, window)

    [(path, body)] = sent
    assert path == f"/sleep-service/sleep/dailySleep/{record['id']}"
    assert body["sleepStartTimestampGMT"] == window.start.timestamp() * 1000
    assert body["sleepEndTimestampGMT"] == ms("06:05")
    assert body["sleepEndTimestampLocal"] - body["sleepEndTimestampGMT"] == 2 * 3600 * 1000
    assert body["somethingElse"] == "kept"


@pytest.mark.parametrize(
    ("status", "expected"), [(429, RateLimited), (401, LoginNeeded), (500, GarminError)]
)
def test_errors_on_edit_are_told_apart(
    api: Any,
    garmin: GarminSleep,
    monkeypatch: pytest.MonkeyPatch,
    status: int,
    expected: type[Exception],
) -> None:
    def fail(*_: Any, **__: Any) -> None:
        error = GarminConnectConnectionError(f"API Error {status}")
        error.response = SimpleNamespace(status_code=status)
        raise error

    monkeypatch.setattr(api.client, "connectapi", lambda path, **_: {"id": 1})
    monkeypatch.setattr(api.client, "put", fail)
    with pytest.raises(GarminError) as caught:
        garmin.set_window(DAY, slept("22:30", "06:05").window)
    assert type(caught.value) is expected


def test_rejected_session_means_login_needed(
    api: Any, garmin: GarminSleep, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*_: Any, **__: Any) -> None:
        raise GarminConnectAuthenticationError("rejected")

    monkeypatch.setattr(api.client, "connectapi", fail)
    with pytest.raises(LoginNeeded):
        garmin.night(DAY)


def test_no_saved_login(tmp_path: Path) -> None:
    with pytest.raises(LoginNeeded, match="run the login command"):
        GarminSleep(tmp_path / "tokens", TZ).night(DAY)
