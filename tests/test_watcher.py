from dataclasses import replace
from datetime import date, timedelta

import pytest
from conftest import DAY, FakeGarmin, FakeMailer, at, slept

from garmin_sleep.config import Config
from garmin_sleep.garmin import GarminError, LoginNeeded, RateLimited
from garmin_sleep.report import build_report
from garmin_sleep.sleep import Window
from garmin_sleep.store import Store
from garmin_sleep.watcher import Watcher

ORIGINAL = slept("23:30", "06:00")
EDITED = slept("22:25", "06:00").window


@pytest.fixture
def watcher(config: Config, garmin: FakeGarmin, store: Store, mailer: FakeMailer) -> Watcher:
    store.set_fact("starts_on", DAY.isoformat())
    return Watcher(config, garmin, store, mailer)


def status(store: Store) -> str:
    row = store.night(DAY)
    assert row
    return row.status


def outcomes(store: Store) -> dict[str, str | None]:
    return {r.label: r.outcome for r in store.readings()}


def test_locked_until_manual_test_passes(
    config: Config, garmin: FakeGarmin, store: Store, mailer: FakeMailer
) -> None:
    garmin.nights[DAY] = ORIGINAL
    Watcher(config, garmin, store, mailer).tick(at("06:30"))
    assert not garmin.writes
    assert not store.nights()


def test_edits_a_new_night_exactly_once(
    watcher: Watcher, garmin: FakeGarmin, store: Store, mailer: FakeMailer
) -> None:
    watcher.tick(at("06:00"))
    assert status(store) == "waiting"
    garmin.nights[DAY] = ORIGINAL
    for minute in range(5, 60, 5):
        watcher.tick(at(f"06:{minute:02d}"))
    assert garmin.writes == [(DAY, EDITED)]
    assert status(store) == "edited"
    assert mailer.subjects == [f"{DAY} edited"]
    assert "Goals missed: none" in mailer.bodies[0]


def test_leaves_a_night_that_meets_the_goals_alone(
    watcher: Watcher, garmin: FakeGarmin, store: Store, mailer: FakeMailer
) -> None:
    garmin.nights[DAY] = slept("22:30", "06:00")
    watcher.tick(at("06:30"))
    watcher.tick(at("06:35"))
    assert not garmin.writes
    assert status(store) == "kept"
    assert mailer.subjects == [f"{DAY} kept"]
    assert "already meets both goals" in mailer.bodies[0]


def test_waits_until_a_later_wake_time_has_passed(watcher: Watcher, garmin: FakeGarmin) -> None:
    garmin.nights[DAY] = slept("23:30", "04:30")  # becomes 22:00 to 05:15
    watcher.tick(at("04:35"))
    assert not garmin.writes
    watcher.tick(at("05:15"))
    assert garmin.writes == [(DAY, slept("22:00", "05:15").window)]


def test_waits_for_garmin_to_work_out_the_time_asleep(watcher: Watcher, garmin: FakeGarmin) -> None:
    garmin.nights[DAY] = replace(ORIGINAL, sleep_seconds=None)
    watcher.tick(at("06:30"))
    assert not garmin.writes
    garmin.nights[DAY] = ORIGINAL
    watcher.tick(at("06:35"))
    assert garmin.writes == [(DAY, EDITED)]


def test_ignores_a_partial_night(watcher: Watcher, garmin: FakeGarmin) -> None:
    garmin.nights[DAY] = slept("02:30", "04:30")
    watcher.tick(at("04:35"))
    assert not garmin.writes


def test_timeout_after_the_edit_landed_is_not_sent_again(
    watcher: Watcher, garmin: FakeGarmin, store: Store
) -> None:
    garmin.nights[DAY] = ORIGINAL
    garmin.write_error = GarminError("timed out")
    watcher.step(at("06:30"))
    assert status(store) == "editing"
    garmin.write_error = None
    watcher.step(at("06:35"))
    assert status(store) == "edited"
    assert len(garmin.writes) == 1


LONG = slept("23:30", "09:00")  # becomes 23:00 to 07:05, expecting 7h55 asleep
FIRST_TRY = slept("23:00", "07:05").window
CORRECTED = slept("23:00", "06:56").window


def test_corrects_the_edit_when_garmin_counts_more_sleep(
    watcher: Watcher, garmin: FakeGarmin, store: Store, mailer: FakeMailer
) -> None:
    garmin.nights[DAY] = LONG
    garmin.extra_sleep = [9]  # 8h04 asleep, over the limit
    watcher.tick(at("09:05"))
    assert garmin.writes == [(DAY, FIRST_TRY), (DAY, CORRECTED)]
    assert mailer.subjects == [f"{DAY} edited"]
    assert "Goals missed: none" in mailer.bodies[0]
    row = store.night(DAY)
    assert row
    assert (row.status, row.original, row.target) == ("edited", LONG.window, CORRECTED)


def test_stops_correcting_after_three_edits(
    watcher: Watcher, garmin: FakeGarmin, store: Store, mailer: FakeMailer
) -> None:
    garmin.nights[DAY] = LONG
    garmin.extra_sleep = [9, 60, 120, 180]  # further off every time
    watcher.tick(at("09:05"))
    assert len(garmin.writes) == 3
    assert status(store) == "edited"
    assert "Goals missed: time asleep" in mailer.bodies[0]


def test_resumes_a_correction_that_was_not_sent(
    watcher: Watcher, garmin: FakeGarmin, store: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    garmin.nights[DAY] = LONG
    garmin.extra_sleep = [9]
    real, calls = garmin.set_window, 0

    def second_write_is_lost(day: date, window: Window) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise GarminError("down")
        real(day, window)

    monkeypatch.setattr(garmin, "set_window", second_write_is_lost)
    watcher.step(at("09:05"))
    assert status(store) == "editing"
    watcher.step(at("09:10"))
    assert status(store) == "edited"
    assert garmin.nights[DAY].window == CORRECTED


def test_gives_up_when_edits_have_no_effect(
    watcher: Watcher, garmin: FakeGarmin, store: Store
) -> None:
    garmin.nights[DAY] = ORIGINAL
    garmin.write_lands = False
    for minute in range(0, 30, 5):
        watcher.tick(at(f"07:{minute:02d}"))
    assert status(store) == "failed"
    assert garmin.writes == [(DAY, EDITED)] * 3


def test_notices_a_revert_and_leaves_it_alone(
    watcher: Watcher, garmin: FakeGarmin, store: Store, mailer: FakeMailer
) -> None:
    garmin.nights[DAY] = ORIGINAL
    watcher.tick(at("06:30"))
    watcher.tick(at("06:45"))
    garmin.nights[DAY] = ORIGINAL  # a sync puts the old times back
    watcher.tick(at("07:30"))
    watcher.tick(at("12:30"))
    watcher.tick(at("06:30") + timedelta(days=1))
    assert outcomes(store) == {
        "now": "held",
        "15 min": "held",
        "1 hour": "reverted",
        "6 hours": "reverted",
        "24 hours": "reverted",
    }
    assert len(garmin.writes) == 1
    assert mailer.subjects == [f"{DAY} edited", f"{DAY} edit reverted"]


def test_no_sleep_by_the_end_of_the_window(
    watcher: Watcher, store: Store, mailer: FakeMailer
) -> None:
    watcher.tick(at("10:55"))
    watcher.tick(at("11:00"))
    assert status(store) == "missed"
    assert mailer.subjects == [f"{DAY} missed"]


def test_login_problem_retries_the_saved_session_before_alerting(
    watcher: Watcher, garmin: FakeGarmin, mailer: FakeMailer
) -> None:
    garmin.read_error = LoginNeeded("rejected")
    assert watcher.step(at("06:00")) == timedelta(minutes=5)
    assert garmin.sessions_forgotten == 1
    assert not mailer.subjects
    assert watcher.step(at("06:05")) == timedelta(hours=1)
    watcher.step(at("07:05"))
    assert mailer.subjects == ["login problem"]
    garmin.read_error = None
    watcher.step(at("08:05"))
    assert mailer.subjects[-1] == "working again"


def test_backs_off_further_each_time_garmin_limits_us(watcher: Watcher, garmin: FakeGarmin) -> None:
    garmin.read_error = RateLimited("slow down")
    waits = [watcher.step(at("06:00")) for _ in range(5)]
    assert [w / timedelta(hours=1) for w in waits] == [0.5, 1, 2, 4, 4]


def test_a_different_problem_still_alerts(
    watcher: Watcher, garmin: FakeGarmin, mailer: FakeMailer
) -> None:
    garmin.read_error = RateLimited("slow down")
    watcher.step(at("06:00"))
    garmin.read_error = LoginNeeded("rejected")
    watcher.step(at("06:30"))
    assert mailer.subjects == ["rate limit problem", "login problem"]


def test_keeps_going_night_after_night(
    watcher: Watcher, garmin: FakeGarmin, store: Store, mailer: FakeMailer
) -> None:
    for offset in range(20):
        day = DAY + timedelta(days=offset)
        now = at("04:00", day)
        while now < at("04:00", day + timedelta(days=1)):
            if now == at("06:10", day):
                garmin.nights[day] = slept("23:30", "06:00", day)
            watcher.step(now)
            now += timedelta(minutes=5)
    watcher.step(at("06:10", DAY + timedelta(days=20)))

    assert [day for day, _ in garmin.writes] == [DAY + timedelta(days=n) for n in range(20)]
    assert len(mailer.subjects) == 20
    report = build_report(store)
    assert "Nights edited: 20 of 21" in report
    assert "Edits still in place after 24 hours: 20 of 20 checked" in report
    assert "Nights longer than intended: 0" in report
    assert "Average change: night +65 min, time asleep +65 min" in report
