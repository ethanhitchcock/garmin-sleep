from datetime import time, timedelta

import pytest
from conftest import DAY, TZ, at, slept

from garmin_sleep.sleep import Window, parse_night, target_window

FIVE = timedelta(minutes=5)


@pytest.mark.parametrize(
    ("start", "end", "new_end"),
    [
        ("22:30", "06:00", "06:05"),
        ("22:33", "06:00", "06:02"),  # 3 minutes go on the front, 2 on the end
        ("22:35", "06:00", "06:00"),
        ("23:30", "06:00", "06:00"),  # late night: the real wake time stays
        ("00:45", "07:00", "07:00"),  # fell asleep after midnight
        ("21:45", "05:30", "06:20"),  # early night: the time cut from the front goes on the end
    ],
)
def test_new_window(start: str, end: str, new_end: str) -> None:
    original = slept(start, end).window
    target = target_window(original, DAY, time(22, 30), FIVE, TZ)
    assert target == slept("22:30", new_end).window
    assert target.length >= original.length + FIVE
    assert target.end >= original.end


def test_refuses_a_night_filed_under_another_day() -> None:
    yesterday = slept("10:00", "11:00", DAY - timedelta(days=1)).window
    with pytest.raises(ValueError, match="would not end on"):
        target_window(yesterday, DAY, time(22, 30), FIVE, TZ)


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
