"""Deterministic exam countdown math for Lumina.

Pure functions only — no database access, no I/O. Given a timetable's
per-weekday class counts, compute how many class instances fall between
two dates, and how many days remain until an exam. These feed the exam
list and the \"classes left before the exam\" constraint on bunking.
"""

from __future__ import annotations

from datetime import date, timedelta


def days_until(exam_date: date, today: date) -> int:
    """Whole days between `today` and `exam_date` (0 if same day, negative if past)."""
    return (exam_date - today).days


def class_instances_between(
    weekday_counts: dict[int, int], start: date, end: date
) -> int:
    """Total class instances on days in [start, end] (both inclusive).

    `weekday_counts` maps ISO weekday (1=Monday .. 7=Sunday) to the number
    of classes that weekday, per the timetable.
    """
    if end < start:
        return 0
    total = 0
    day = start
    while day <= end:
        total += weekday_counts.get(day.isoweekday(), 0)
        day += timedelta(days=1)
    return total
