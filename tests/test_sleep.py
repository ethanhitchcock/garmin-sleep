from datetime import time, timedelta

import pytest
from conftest import DAY, TZ, at, slept

from garmin_sleep.config import Config
from garmin_sleep.sleep import Goals, Window, parse_night, target_window

GOALS = Goals(time(22), time(23), timedelta(hours=7), timedelta(hours=8))


def hours(text: str) -> int:
    h, m = text.split("h")
    return int(h) * 3600 + int(m) * 60


@pytest.mark.parametrize(
    ("start", "end", "asleep", "new_start", "new_end", "new_asleep"),
    [
        ("22:40", "06:30", "7h30", "22:40", "06:30", "7h30"),  # already meets both: untouched
        ("22:00", "05:30", "7h00", "22:00", "05:30", "7h00"),  # the limits count as met
        # Bedtime is enough, so the real wake time stays
        ("23:30", "06:30", "6h40", "22:35", "06:30", "7h35"),
        ("00:45", "07:00", "6h00", "22:52", "07:00", "7h53"),  # fell asleep after midnight
        ("20:05", "07:00", "9h05", "22:05", "07:00", "7h05"),
        ("21:00", "08:30", "9h00", "22:30", "08:30", "7h30"),
        ("20:15", "08:20", "10h15", "22:45", "08:20", "7h45"),
        # No bedtime is enough, so the wake time moves too
        ("22:10", "07:30", "9h00", "23:00", "07:15", "7h55"),
        ("23:20", "09:00", "8h20", "23:00", "08:15", "7h55"),
        ("23:30", "04:30", "4h40", "22:00", "05:25", "7h05"),
    ],
)
def test_new_window(
    start: str, end: str, asleep: str, new_start: str, new_end: str, new_asleep: str
) -> None:
    original = slept(start, end).window
    target = target_window(original, hours(asleep), DAY, GOALS, TZ)
    assert target == slept(new_start, new_end).window
    seconds = hours(asleep) + int((target.length - original.length).total_seconds())
    assert seconds == hours(new_asleep)
    assert GOALS.missed(target, seconds, DAY, TZ) == []


def test_every_night_ends_up_meeting_both_goals() -> None:
    for start in range(18 * 60, 28 * 60, 13):
        for length in range(180, 14 * 60, 17):
            for awake in (0, 25, 90):
                begin = at("00:00") - timedelta(days=1) + timedelta(minutes=start)
                original = Window(begin, begin + timedelta(minutes=length))
                if original.end.astimezone(TZ).date() != DAY:
                    continue
                asleep = (length - awake) * 60
                target = target_window(original, asleep, DAY, GOALS, TZ)
                seconds = asleep + int((target.length - original.length).total_seconds())
                assert GOALS.missed(target, seconds, DAY, TZ) == [], (original, awake)


def test_refuses_a_night_filed_under_another_day() -> None:
    yesterday = slept("10:00", "11:00", DAY - timedelta(days=1)).window
    with pytest.raises(ValueError, match="does not end on"):
        target_window(yesterday, 3600, DAY, GOALS, TZ)


@pytest.mark.parametrize(
    "env",
    [
        {"BEDTIME_FROM": "23:00", "BEDTIME_TO": "22:00"},
        {"SLEEP_HOURS_MIN": "8", "SLEEP_HOURS_MAX": "7"},
    ],
)
def test_refuses_goals_that_cannot_be_met(env: dict[str, str]) -> None:
    with pytest.raises(ValueError, match="must be"):
        Config.from_env(env)


def test_bedtimes_can_cross_midnight() -> None:
    goals = Config.from_env({"BEDTIME_FROM": "23:30", "BEDTIME_TO": "00:30"}).goals
    assert goals.bedtimes(DAY, TZ) == (at("23:30") - timedelta(days=1), at("00:30"))


def test_parses_garmin_payload() -> None:
    night = parse_night(
        {
            "dailySleepDTO": {
                "sleepStartTimestampGMT": int(at("00:10").timestamp() * 1000),
                "sleepEndTimestampGMT": int(at("06:10").timestamp() * 1000),
                "sleepTimeSeconds": 21000,
                "sleepScores": {"overall": {"value": 77}},
            }
        }
    )
    assert night
    assert night.window == Window(at("00:10"), at("06:10"))
    assert (night.sleep_seconds, night.score, night.deep_seconds) == (21000, 77, None)


@pytest.mark.parametrize(
    "payload", [None, {}, {"dailySleepDTO": None}, {"dailySleepDTO": {"id": None}}]
)
def test_no_sleep_yet(payload: object) -> None:
    assert parse_night(payload) is None
