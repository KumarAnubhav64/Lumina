"""Deterministic scheduling of daily activity goals into free gaps (Slice H/I).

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

Slice I — negotiation
----------------------
`fit_negotiated` adds a minimum-viable-effort floor per goal. A goal that
can't fit in full is renegotiated down to its floor (never abandoned if the
floor fits), and a `scale` < 1.0 (busy day) reduces every full target first.
Plans are computed on demand, so a timetable change automatically
renegotiates the plan. Anything that can't fit even the floor is reported
as unscheduled — never invented.
"""

from __future__ import annotations

import math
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
    # Viable-effort floor for negotiation (Slice I). 0 = no floor (plain fit).
    min_minutes: int = 0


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
    # (activity, wanted minutes, actually fit minutes) — negotiated-down goals.
    scaled: tuple[tuple[str, int, int], ...] = ()


def format_minutes(minutes: int) -> str:
    """'240' → '4h', '90' → '1h 30m', '30' → '30m'."""
    hours, rem = divmod(minutes, 60)
    if hours and rem:
        return f"{hours}h {rem}m"
    if hours:
        return f"{hours}h"
    return f"{rem}m"


def default_minimum_minutes(minutes: int) -> int:
    """Viable-effort floor when the user doesn't set one: max(15, minutes/4)."""
    return max(15, math.ceil(minutes / 4))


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
    """Fit daily goals into a day's free windows; report anything that didn't fit.

    Plain fit (Slice H): partial sessions are kept and the leftover is
    reported as unscheduled. `min_minutes` on goals is ignored — use
    `fit_negotiated` for Slice I negotiation.
    """
    return _fit_core(
        gaps,
        activities,
        last_class_end=last_class_end,
        day_start=day_start,
        day_end=day_end,
        min_session_minutes=min_session_minutes,
        scale=1.0,
        negotiate=False,
    )


def fit_negotiated(
    gaps: Iterable[Gap],
    activities: Iterable[ActivityGoal],
    *,
    last_class_end: time | None = None,
    day_start: time = DEFAULT_DAY_START,
    day_end: time = DEFAULT_DAY_END,
    min_session_minutes: int = MIN_SESSION_MINUTES,
    scale: float = 1.0,
) -> ActivityPlan:
    """Fit goals with negotiation (Slice I).

    - `scale` (0 < scale <= 1) reduces every full target first (busy day).
    - A goal that can't fit in full is renegotiated down to `min_minutes`
      and recorded in `plan.scaled` as (name, wanted, fit).
    - A goal that can't fit even its floor is fully dropped and reported as
      unscheduled (no sub-floor sessions are invented).
    """
    return _fit_core(
        gaps,
        activities,
        last_class_end=last_class_end,
        day_start=day_start,
        day_end=day_end,
        min_session_minutes=min_session_minutes,
        scale=scale,
        negotiate=True,
    )


def _fit_core(
    gaps: Iterable[Gap],
    activities: Iterable[ActivityGoal],
    *,
    last_class_end: time | None,
    day_start: time,
    day_end: time,
    min_session_minutes: int,
    scale: float,
    negotiate: bool,
) -> ActivityPlan:
    """Shared window machinery for plain and negotiated fitting."""
    if min_session_minutes <= 0:
        raise ValueError("min_session_minutes must be positive")
    if not 0 < scale <= 1:
        raise ValueError("scale must be in (0, 1]")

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

    def _window_state() -> dict[int, time]:
        windows = gap_windows + ([end_window] if end_window else [])
        return {id(w): w.free_from for w in windows}

    def _restore(state: dict[int, time]) -> None:
        windows = gap_windows + ([end_window] if end_window else [])
        for w in windows:
            w.free_from = state[id(w)]

    sessions: list[PlannedSession] = []
    unscheduled: list[tuple[str, int]] = []
    scaled: list[tuple[str, int, int]] = []

    def _fill(name: str, minutes: int) -> int:
        """Schedule as much of `minutes` as possible; return minutes not scheduled."""
        remaining = minutes
        while remaining > 0:
            best = _best_window()
            if best is None:
                break
            take = min(remaining, best.capacity)
            start = best.free_from
            end = _add_minutes(start, take)
            sessions.append(PlannedSession(name, start, end, take))
            best.free_from = end
            remaining -= take
        return remaining

    for goal in sorted(activities, key=lambda a: (-a.minutes_per_day, a.name)):
        if goal.minutes_per_day <= 0:
            continue
        full_target = max(math.ceil(goal.minutes_per_day * scale), 0)
        effective_min = max(goal.min_minutes, 0) if negotiate else 0
        target = max(full_target, effective_min)
        if target <= 0:
            continue

        if negotiate and effective_min > 0 and effective_min < target:
            # Try the full (possibly scaled) target; if it can't fit, roll
            # back and renegotiate down to the viable floor.
            state = _window_state()
            sessions_before = len(sessions)
            unmet = _fill(goal.name, target)
            if unmet > 0:
                _restore(state)
                del sessions[sessions_before:]
                unmet = _fill(goal.name, effective_min)
                if unmet > 0:
                    _restore(state)
                    del sessions[sessions_before:]
                    unscheduled.append((goal.name, goal.minutes_per_day))
                else:
                    scaled.append((goal.name, goal.minutes_per_day, effective_min))
            elif target < goal.minutes_per_day:
                scaled.append((goal.name, goal.minutes_per_day, target))
        else:
            unmet = _fill(goal.name, target)
            if unmet > 0:
                unscheduled.append((goal.name, unmet))
            elif negotiate and target < goal.minutes_per_day:
                # Scale clamped the target (busy day) or it equals the floor
                # and fit fully — still less than the full ask, so note it.
                scaled.append((goal.name, goal.minutes_per_day, target))

    sessions.sort(key=lambda s: _to_minutes(s.start))
    return ActivityPlan(tuple(sessions), tuple(unscheduled), tuple(scaled))
