"""Conservative subset of OSM opening_hours, for user-confirmed draft inputs only."""

import re
from datetime import date

WEEKDAYS = ("Mo", "Tu", "We", "Th", "Fr", "Sa", "Su")
DAY = r"(?:Mo|Tu|We|Th|Fr|Sa|Su)"
DAY_LIST = rf"{DAY}(?:-{DAY})?(?:,{DAY}(?:-{DAY})?)*"
CLOCK = r"[0-9]{2}:[0-9]{2}"
SPAN = rf"{CLOCK}-{CLOCK}"
RULE = re.compile(rf"(?:(?P<days>{DAY_LIST})[ \t]+)?(?P<hours>{SPAN}(?:,{SPAN})*|off|closed)")
MAX_WINDOWS = 8


def _minutes(clock: str) -> int:
    hour, minute = map(int, clock.split(":"))
    if hour > 24 or minute >= 60 or (hour == 24 and minute != 0):
        raise ValueError("Invalid clock")
    return hour * 60 + minute


def _weekdays(raw: str | None) -> set[int]:
    if raw is None:
        return set(range(7))
    result: set[int] = set()
    for item in raw.split(","):
        start, _, end = item.partition("-")
        first = WEEKDAYS.index(start)
        last = WEEKDAYS.index(end) if end else first
        # Wrapped ranges are outside this deliberately narrow parser.
        if first > last:
            raise ValueError("Unsupported wrapped weekdays")
        days = set(range(first, last + 1))
        if result & days:
            raise ValueError("Overlapping weekdays")
        result.update(days)
    return result


def _windows(raw: str) -> tuple[tuple[int, int], ...]:
    if raw in {"off", "closed"}:
        return ()
    items = raw.split(",")
    if len(items) > MAX_WINDOWS:
        raise ValueError("Too many daily windows")
    windows: list[tuple[int, int]] = []
    for item in items:
        start, end = map(_minutes, item.split("-"))
        if start >= end or start >= 1440:
            raise ValueError("Overnight or invalid hours are unsupported")
        windows.append((start, end))
    merged: list[tuple[int, int]] = []
    for start, end in sorted(windows):
        if merged and start < merged[-1][1]:
            raise ValueError("Overlapping windows")
        if merged and start == merged[-1][1]:
            merged[-1] = (merged[-1][0], end)
        else:
            merged.append((start, end))
    return tuple(merged)


def weekly_windows(raw: str | None, day: date) -> tuple[tuple[int, int], ...] | None:
    """None = unknown/unsupported. Empty = no window in the recorded weekly pattern.

    Never treat a partially parsed expression as opening evidence: a later holiday,
    exception, or overlapping rule may override an earlier rule.
    """
    if raw is None or not raw.strip() or len(raw) > 1000:
        return None
    raw = raw.strip()
    if raw == "24/7":
        return ((0, 1440),)
    rules = raw.split(";")
    if len(rules) > 7:
        return None
    by_day: dict[int, tuple[tuple[int, int], ...]] = {}
    try:
        for rule in rules:
            match = RULE.fullmatch(rule.strip())
            if match is None:
                return None
            days = _weekdays(match.group("days"))
            windows = _windows(match.group("hours"))
            if any(index in by_day for index in days):
                return None
            for index in days:
                by_day[index] = windows
    except ValueError:
        return None
    return by_day.get(day.weekday(), ())
