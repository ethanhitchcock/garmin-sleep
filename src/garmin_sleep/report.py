"""Plain-text results so far."""

from statistics import mean
from zoneinfo import ZoneInfo

from .sleep import TOLERANCE, Window
from .store import Store

NIGHTS_LISTED = 14


def describe_window(window: Window, tz: ZoneInfo) -> str:
    start, end = window.start.astimezone(tz), window.end.astimezone(tz)
    return f"{start:%H:%M} to {end:%H:%M} ({duration(window.length.total_seconds())})"


def duration(seconds: float | None) -> str:
    if seconds is None:
        return "unknown"
    minutes = round(seconds / 60)
    return f"{minutes // 60}h{minutes % 60:02d}"


def build_report(store: Store) -> str:
    nights = {n.day: n for n in store.nights()}
    if not nights:
        return "No nights yet."
    readings = store.readings()
    edited = [n for n in nights.values() if n.status == "edited"]
    final = [r.outcome for r in readings if r.label == "24 hours" and r.outcome]
    too_long = {
        r.day
        for r in readings
        if r.window
        and (target := nights[r.day].target)
        and r.window.length > target.length + TOLERANCE
    }
    errors = store.error_counts()

    lines = [
        f"Nights edited: {len(edited)} of {len(nights)}",
        f"Edits still in place after 24 hours: {final.count('held')} of {len(final)} checked",
        f"Nights longer than intended: {len(too_long)}",
        f"Login problems: {errors.get('login', 0)}",
    ]

    longer = [
        (n.target.length - n.original.length).total_seconds() / 60
        for n in edited
        if n.target and n.original
    ]
    asleep = [
        (r.sleep_seconds - before) / 60
        for r in readings
        if r.label == "now"
        and r.sleep_seconds is not None
        and (before := nights[r.day].original_sleep_seconds) is not None
    ]
    if longer and asleep:
        lines.append(
            f"Average change: night {mean(longer):+.0f} min, time asleep {mean(asleep):+.0f} min"
        )

    lines += ["", f"Last {NIGHTS_LISTED} nights:"]
    for day, night in list(nights.items())[-NIGHTS_LISTED:]:
        checks = [f"{r.label}: {r.outcome}" for r in readings if r.day == day and r.outcome]
        detail = ", ".join(checks) or night.note or ""
        lines.append(f"  {day} {night.status:8} {detail}".rstrip())
    if errors:
        lines += ["", "Errors: " + ", ".join(f"{kind} {n}" for kind, n in sorted(errors.items()))]
    return "\n".join(lines)
