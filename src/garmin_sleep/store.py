"""SQLite record of every night. Times are stored as whole UTC seconds."""

import sqlite3
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from .sleep import Night, Window

SCHEMA = """
CREATE TABLE IF NOT EXISTS nights (
    day TEXT PRIMARY KEY,
    status TEXT NOT NULL,
    seen_at INTEGER,
    original_start INTEGER,
    original_end INTEGER,
    original_sleep_seconds INTEGER,
    original_score INTEGER,
    target_start INTEGER,
    target_end INTEGER,
    attempts INTEGER NOT NULL DEFAULT 0,
    edited_at INTEGER,
    note TEXT
);
CREATE TABLE IF NOT EXISTS readings (
    day TEXT NOT NULL REFERENCES nights(day),
    label TEXT NOT NULL,
    due_at INTEGER NOT NULL,
    taken_at INTEGER,
    outcome TEXT,
    start INTEGER,
    end INTEGER,
    sleep_seconds INTEGER,
    deep_seconds INTEGER,
    light_seconds INTEGER,
    rem_seconds INTEGER,
    awake_seconds INTEGER,
    score INTEGER,
    PRIMARY KEY (day, label)
);
CREATE TABLE IF NOT EXISTS errors (at INTEGER NOT NULL, kind TEXT NOT NULL, message TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS facts (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""

# Nights that may still be edited.
OPEN = ("waiting", "seen", "editing")


@dataclass(frozen=True)
class NightRow:
    day: date
    status: str
    original: Window | None
    original_sleep_seconds: int | None
    target: Window | None
    attempts: int
    note: str | None


@dataclass(frozen=True)
class ReadingRow:
    day: date
    label: str
    outcome: str | None
    window: Window | None
    sleep_seconds: int | None


class Store:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path, isolation_level=None)  # each statement commits
        self._db.row_factory = sqlite3.Row
        self._db.executescript(SCHEMA)

    # Nights

    def add_night(self, day: date) -> None:
        self._db.execute(
            "INSERT INTO nights (day, status) VALUES (?, 'waiting')", (day.isoformat(),)
        )

    def night(self, day: date) -> NightRow | None:
        row = self._db.execute("SELECT * FROM nights WHERE day = ?", (day.isoformat(),)).fetchone()
        return _night_row(row) if row else None

    def nights(self) -> list[NightRow]:
        return [_night_row(r) for r in self._db.execute("SELECT * FROM nights ORDER BY day")]

    def record_original(self, day: date, night: Night, now: datetime) -> None:
        """Save the unedited night. Refuses once an edit has begun, so it can't be overwritten."""
        self._db.execute(
            """UPDATE nights SET status = 'seen', seen_at = coalesce(seen_at, :now),
                   original_start = :start, original_end = :end,
                   original_sleep_seconds = :sleep, original_score = :score
               WHERE day = :day AND status IN ('waiting', 'seen')""",
            {
                "day": day.isoformat(),
                "now": _ts(now),
                "start": _ts(night.window.start),
                "end": _ts(night.window.end),
                "sleep": night.sleep_seconds,
                "score": night.score,
            },
        )

    def begin_attempt(self, day: date, target: Window) -> None:
        self._db.execute(
            """UPDATE nights SET status = 'editing', attempts = attempts + 1,
                   target_start = ?, target_end = ? WHERE day = ?""",
            (_ts(target.start), _ts(target.end), day.isoformat()),
        )

    def finish_edit(
        self, day: date, night: Night, now: datetime, later: dict[str, timedelta]
    ) -> None:
        """Mark the night as edited, save the first reading and schedule the later ones."""
        with self._db:
            self._db.execute("BEGIN")
            self._db.execute(
                "UPDATE nights SET status = 'edited', edited_at = ? WHERE day = ?",
                (_ts(now), day.isoformat()),
            )
            for label, delay in {"now": timedelta(0), **later}.items():
                self._db.execute(
                    "INSERT INTO readings (day, label, due_at) VALUES (?, ?, ?)",
                    (day.isoformat(), label, _ts(now + delay)),
                )
            self.save_reading(day, "now", "held", night, now)

    def close_night(self, day: date, status: str, note: str) -> None:
        self._db.execute(
            "UPDATE nights SET status = ?, note = ? WHERE day = ?", (status, note, day.isoformat())
        )

    # Readings

    def due_readings(self, now: datetime) -> list[ReadingRow]:
        rows = self._db.execute(
            "SELECT * FROM readings WHERE taken_at IS NULL AND due_at <= ? ORDER BY due_at",
            (_ts(now),),
        )
        return [_reading_row(r) for r in rows]

    def readings(self) -> list[ReadingRow]:
        return [_reading_row(r) for r in self._db.execute("SELECT * FROM readings ORDER BY due_at")]

    def save_reading(
        self, day: date, label: str, outcome: str, night: Night | None, now: datetime
    ) -> None:
        self._db.execute(
            """UPDATE readings SET taken_at = ?, outcome = ?, start = ?, end = ?,
                   sleep_seconds = ?, deep_seconds = ?, light_seconds = ?, rem_seconds = ?,
                   awake_seconds = ?, score = ? WHERE day = ? AND label = ?""",
            (
                _ts(now),
                outcome,
                _ts(night.window.start) if night else None,
                _ts(night.window.end) if night else None,
                night.sleep_seconds if night else None,
                night.deep_seconds if night else None,
                night.light_seconds if night else None,
                night.rem_seconds if night else None,
                night.awake_seconds if night else None,
                night.score if night else None,
                day.isoformat(),
                label,
            ),
        )

    def cancel_readings(self, day: date) -> None:
        self._db.execute(
            "DELETE FROM readings WHERE day = ? AND taken_at IS NULL", (day.isoformat(),)
        )

    # Errors and single facts

    def add_error(self, now: datetime, kind: str, message: str) -> None:
        self._db.execute("INSERT INTO errors VALUES (?, ?, ?)", (_ts(now), kind, message))

    def error_counts(self) -> dict[str, int]:
        return dict(self._db.execute("SELECT kind, count(*) FROM errors GROUP BY kind").fetchall())

    def fact(self, key: str) -> str | None:
        row = self._db.execute("SELECT value FROM facts WHERE key = ?", (key,)).fetchone()
        return str(row["value"]) if row else None

    def set_fact(self, key: str, value: str) -> None:
        self._db.execute("INSERT OR REPLACE INTO facts VALUES (?, ?)", (key, value))

    def clear_fact(self, key: str) -> None:
        self._db.execute("DELETE FROM facts WHERE key = ?", (key,))


def window_to_text(window: Window) -> str:
    return f"{_ts(window.start)},{_ts(window.end)}"


def window_from_text(text: str) -> Window:
    start, end = text.split(",")
    return Window(_dt(int(start)), _dt(int(end)))


def _ts(value: datetime) -> int:
    return round(value.timestamp())


def _dt(value: int) -> datetime:
    return datetime.fromtimestamp(value, UTC)


def _window(start: int | None, end: int | None) -> Window | None:
    return None if start is None or end is None else Window(_dt(start), _dt(end))


def _night_row(row: sqlite3.Row) -> NightRow:
    return NightRow(
        day=date.fromisoformat(row["day"]),
        status=row["status"],
        original=_window(row["original_start"], row["original_end"]),
        original_sleep_seconds=row["original_sleep_seconds"],
        target=_window(row["target_start"], row["target_end"]),
        attempts=row["attempts"],
        note=row["note"],
    )


def _reading_row(row: sqlite3.Row) -> ReadingRow:
    return ReadingRow(
        day=date.fromisoformat(row["day"]),
        label=row["label"],
        outcome=row["outcome"],
        window=_window(row["start"], row["end"]),
        sleep_seconds=row["sleep_seconds"],
    )
