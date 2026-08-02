"""Deterministic free-gap detection for Lumina.

Pure functions only — no database access, no I/O. Day-scoped: `slots`
describe a single day's classes (already filtered to the right weekday by
the caller, e.g. the services layer).

Semantics
---------
- A slot is a half-open interval [start, end).
- A "gap" is a free block *between two consecutive classes* — the
  day-start / day-end edges are not gaps (design.md §10: "detect idle gaps
  between classes").
- `current_gap` reports the raw gap containing `now` even if it is shorter
  than the nudge threshold — the caller decides whether to nudge.

All public functions validate slots uniformly (start < end, no overlaps)
and raise ValueError on bad input. Arithmetic is exact to the microsecond;
gap durations are floored to whole minutes.

The reasoning agent reasons over these gaps; it never computes them
(see design.md §11, §17.4).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import time
from typing import Sequence

DEFAULT_MIN_GAP_MINUTES = 30

_MICROS_PER_SECOND = 1_000_000
_MICROS_PER_MINUTE = 60_000_000


@dataclass(frozen=True)
class TimeSlot:
    """A single class on a day: half-open interval [start, end)."""

    start: time
    end: time


@dataclass(frozen=True)
class Gap:
    """A free block of time between two consecutive classes."""

    start: time
    end: time
    duration_minutes: int


def _to_micros(t: time) -> int:
    """Exact microseconds since midnight, preserving seconds/microseconds."""
    return ((t.hour * 60 + t.minute) * 60 + t.second) * _MICROS_PER_SECOND + t.microsecond


def _from_micros(us: int) -> time:
    total_seconds, microsecond = divmod(us, _MICROS_PER_SECOND)
    hour, minute, second = (total_seconds // 3600) % 24, (total_seconds % 3600) // 60, total_seconds % 60
    return time(hour, minute, second, microsecond)


def _validate_slot(slot: TimeSlot) -> None:
    if slot.start >= slot.end:
        raise ValueError(f"slot start must be before end, got {slot.start} - {slot.end}")


def _ordered_slots(slots: Sequence[TimeSlot]) -> list[TimeSlot]:
    return sorted(slots, key=lambda s: _to_micros(s.start))


def _validate_slots(slots: Sequence[TimeSlot]) -> list[TimeSlot]:
    """Validate slot shape and detect overlaps; returns slots sorted by start.

    Shared by every public function so bad input behaves consistently.
    """
    ordered = _ordered_slots(slots)
    previous_end: int | None = None
    for slot in ordered:
        _validate_slot(slot)
        start = _to_micros(slot.start)
        if previous_end is not None and start < previous_end:
            raise ValueError(
                f"overlapping timetable slots: previous ends at "
                f"{_from_micros(previous_end)}, next starts at {slot.start}"
            )
        previous_end = max(previous_end or 0, _to_micros(slot.end))
    return ordered


def _all_between_class_gaps(slots: Sequence[TimeSlot]) -> list[Gap]:
    """All gaps between consecutive classes, unfiltered (back-to-back classes
    produce no gap at all)."""
    ordered = _validate_slots(slots)
    gaps: list[Gap] = []
    previous_end: int | None = None
    for slot in ordered:
        start = _to_micros(slot.start)
        end = _to_micros(slot.end)
        if previous_end is not None and start > previous_end:
            gaps.append(
                Gap(
                    _from_micros(previous_end),
                    slot.start,
                    (start - previous_end) // _MICROS_PER_MINUTE,
                )
            )
        previous_end = end
    return gaps


def find_gaps(
    slots: Sequence[TimeSlot], min_gap_minutes: int = DEFAULT_MIN_GAP_MINUTES
) -> list[Gap]:
    """Gaps between classes of at least `min_gap_minutes`, sorted by start."""
    if min_gap_minutes < 0:
        raise ValueError(f"min_gap_minutes must be >= 0, got {min_gap_minutes}")
    return [g for g in _all_between_class_gaps(slots) if g.duration_minutes >= min_gap_minutes]


def current_class(slots: Sequence[TimeSlot], now: time) -> TimeSlot | None:
    """The class in progress at `now`, or None if not in class."""
    for slot in _validate_slots(slots):
        if slot.start <= now < slot.end:
            return slot
    return None


def next_class(slots: Sequence[TimeSlot], now: time) -> TimeSlot | None:
    """The first class that starts strictly after `now`, or None if none today."""
    for slot in _validate_slots(slots):
        if slot.start > now:
            return slot
    return None


def current_gap(slots: Sequence[TimeSlot], now: time) -> Gap | None:
    """The between-classes gap containing `now`, or None if in class / no gap.

    Returns the gap regardless of length — apply `find_gaps` thresholds
    where you need them.
    """
    for gap in _all_between_class_gaps(slots):
        if gap.start <= now < gap.end:
            return gap
    return None
