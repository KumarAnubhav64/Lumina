"""Deterministic scheduling of daily activity goals into free gaps (Slice H).

Pure functions only — no DB, no I/O. Given a day's between-class gaps and
the user's daily goals (e.g. DSA 4h, Japanese 30min), produce a concrete
plan: which activity to do, where, and how long.

Rule (design.md §11): this is part of the deterministic core — the LLM may
explain the plan but never computes it.

Windows
-------
- Between-class gaps (from `logic.gaps`) are the primary study windows.
- After the last class until `day_end` (default 22:00) is also usable — a
  4h daily goal rarely fits between classes alone.
- A day with no classes uses [day_start, day_end] as one big window.

The greedy rule is simple and deterministic: activities are filled in
largest-first order. Between-class gaps are used before the end-of-day
window (gap nudges are the product's proactive core — free time between
classes is the precious resource), taking the largest gap first; the
end-of-day window is overflow only. Sessions shorter than
`min_session_minutes` are not created; leftover minutes are reported as
unscheduled rather than invented.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import time
from typing import Iterable

from logic.gaps import Gap

DEFAULT_DAY_START = time(9, 0)
DEFAULT_DAY_END = time(22, 0)
MIN_SESSION_MINUTES = 10


@dataclass(frozen=True)
class ActivityGoal:
    name: str
    minutes_per_day: int


@dataclass(frozen=True)
class PlannedSession:
    activity: str
    start: time
    end: time
    minutes: int


@dataclass(frozen=True)
class ActivityPlan:
    sessions: tuple[PlannedSession, ...]  # sorted by start time
    unscheduled: tuple[tuple[str, int], ...]  # (activity, minutes that didn't fit)


def format_minutes(minutes: int) -> str:
    """'240' → '4h', '90' → '1h 30m', '30' → '30m'."""
    hours, rem = divmod(minutes, 60)
    if hours and rem:
        return f"{hours}h {rem}m"
    if hours:
        return f"{hours}h"
    return f"{rem}m"


def _to_minutes(t: time) -> int:
    return t.hour * 60 + t.minute


def _add_minutes(t: time, minutes: int) -> time:
    total = _to_minutes(t) + minutes
    return time(total // 60 % 24, total % 60)


class _Window:
    """A usable block of free time with a moving fill cursor."""

    __slots__ = ("start", "end", "free_from")

    def __init__(self, start: time, end: time) -> None:
        self.start = start
        self.end = end
        self.free_from = start

    @property
    def capacity(self) -> int:
        return max(0, _to_minutes(self.end) - _to_minutes(self.free_from))


def fit_activities(
    gaps: Iterable[Gap],
    activities: Iterable[ActivityGoal],
    *,
    last_class_end: time | None = None,
    day_start: time = DEFAULT_DAY_START,
    day_end: time = DEFAULT_DAY_END,
    min_session_minutes: int = MIN_SESSION_MINUTES,
) -> ActivityPlan:
    """Fit daily goals into a day's free windows; report anything that didn't fit."""
    if min_session_minutes <= 0:
        raise ValueError("min_session_minutes must be positive")

    gap_windows: list[_Window] = []
    for gap in gaps:
        if gap.duration_minutes >= min_session_minutes:
            gap_windows.append(_Window(gap.start, gap.end))

    end_window: _Window | None = None
    if last_class_end is not None:
        # End-of-day window: after the last class until day_end — overflow only.
        if _to_minutes(last_class_end) < _to_minutes(day_end):
            usable = _to_minutes(day_end) - _to_minutes(last_class_end)
            if usable >= min_session_minutes:
                end_window = _Window(last_class_end, day_end)
    elif not gaps:
        # No classes at all today — the whole [day_start, day_end] is usable.
        usable = _to_minutes(day_end) - _to_minutes(day_start)
        if usable >= min_session_minutes:
            end_window = _Window(day_start, day_end)

    def _best_window() -> _Window | None:
        """Largest remaining between-class gap; the end-of-day window is used
        only as overflow once every gap is too small to be worth a session."""
        best_gap = max(
            (w for w in gap_windows if w.capacity >= min_session_minutes),
            key=lambda w: w.capacity,
            default=None,
        )
        if best_gap is not None:
            return best_gap
        if end_window is not None and end_window.capacity >= min_session_minutes:
            return end_window
        return None

    sessions: list[PlannedSession] = []
    unscheduled: list[tuple[str, int]] = []
    for goal in sorted(activities, key=lambda a: (-a.minutes_per_day, a.name)):
        if goal.minutes_per_day <= 0:
            continue
        remaining = goal.minutes_per_day
        while remaining > 0:
            best = _best_window()
            if best is None:
                break
            take = min(remaining, best.capacity)
            start = best.free_from
            end = _add_minutes(start, take)
            sessions.append(PlannedSession(goal.name, start, end, take))
            best.free_from = end
            remaining -= take
        if remaining > 0:
            unscheduled.append((goal.name, remaining))

    sessions.sort(key=lambda s: _to_minutes(s.start))
    return ActivityPlan(tuple(sessions), tuple(unscheduled))
