from datetime import datetime, timedelta

import pytest
from conftest import FakeGarmin, slept

from garmin_sleep.cli import manual_test, restore
from garmin_sleep.config import Config
from garmin_sleep.garmin import GarminError
from garmin_sleep.store import Store


@pytest.fixture(autouse=True)
def say_yes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("builtins.input", lambda _: "y")


def test_manual_test_puts_the_night_back_and_unlocks(
    config: Config, garmin: FakeGarmin, store: Store
) -> None:
    today = datetime.now(config.timezone).date()
    day = today - timedelta(days=3)
    original = slept("23:10", "06:00", day)
    garmin.nights[day] = original
    assert manual_test(day, config, garmin, store)
    assert len(garmin.writes) == 2
    assert garmin.nights[day].window == original.window
    assert store.fact("starts_on") == (today + timedelta(days=1)).isoformat()


def test_manual_test_stays_locked_when_the_edit_does_nothing(
    config: Config, garmin: FakeGarmin, store: Store
) -> None:
    day = datetime.now(config.timezone).date() - timedelta(days=3)
    garmin.nights[day] = slept("23:10", "06:00", day)
    garmin.write_lands = False
    assert not manual_test(day, config, garmin, store)
    assert store.fact("starts_on") is None


def test_failed_restore_keeps_the_original_for_another_try(
    config: Config, garmin: FakeGarmin, store: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    day = datetime.now(config.timezone).date() - timedelta(days=3)
    original = slept("23:10", "06:00", day)
    garmin.nights[day] = original
    real, calls = garmin.set_window, 0

    def second_write_fails(*args: object) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise GarminError("down")
        real(*args)  # type: ignore[arg-type]

    monkeypatch.setattr(garmin, "set_window", second_write_fails)
    assert not manual_test(day, config, garmin, store)
    with pytest.raises(ValueError, match="already edited"):
        manual_test(day, config, garmin, store)
    assert restore(day, config, garmin, store)
    assert garmin.nights[day].window == original.window


def test_manual_test_refuses_last_night(config: Config, garmin: FakeGarmin, store: Store) -> None:
    with pytest.raises(ValueError, match="before today"):
        manual_test(datetime.now(config.timezone).date(), config, garmin, store)


def test_manual_test_refuses_a_night_that_would_not_change(
    config: Config, garmin: FakeGarmin, store: Store
) -> None:
    day = datetime.now(config.timezone).date() - timedelta(days=3)
    garmin.nights[day] = slept("22:30", "06:00", day)
    with pytest.raises(ValueError, match="would not be changed"):
        manual_test(day, config, garmin, store)
    assert not garmin.writes
