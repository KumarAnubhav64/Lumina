"""DB bridge for daily activity goals + deterministic day planning (Slice H/I).

Thin layer: loads goals and the day's classes, hands them to the pure
scheduler in `logic.scheduling`. No business rules beyond validation.

Slice I: goals carry a minimum-viable-effort floor (explicit or defaulted)
and busy days scale every goal to 50% — `plan_for_day` renegotiates via
`fit_negotiated`. Plans are computed on demand, so a timetable change
automatically renegotiates.
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import func
from sqlalchemy.orm import Session

from logic.gaps import find_gaps
from logic.scheduling import (
    ActivityGoal,
    ActivityPlan,
    default_minimum_minutes,
    fit_negotiated,
)
from models.activity import DailyActivity
from services.timetable_service import entries_for_date, slots_for_entries

BUSY_CLASS_THRESHOLD = 5  # a day with >= 5 classes is a busy day
BUSY_DAY_SCALE = 0.5  # busy days scale every goal's full target down


def _find_by_name(db: Session, name: str) -> DailyActivity | None:
    """Case-insensitive lookup so /remove dsa works after /add DSA."""
    return (
        db.query(DailyActivity)
        .filter(func.lower(DailyActivity.name) == name.strip().lower())
        .first()
    )


def list_activities(db: Session) -> list[DailyActivity]:
    """Goals sorted biggest-first (matches scheduling priority)."""
    return (
        db.query(DailyActivity)
        .order_by(DailyActivity.minutes_per_day.desc(), DailyActivity.name)
        .all()
    )


def add_activity(
    db: Session,
    name: str,
    minutes_per_day: int,
    min_minutes: int | None = None,
) -> DailyActivity:
    """Create a goal. Raises ValueError on empty name, non-positive minutes,
    an out-of-range minimum, or a duplicate name (case-insensitive;
    change = remove + re-add).

    `min_minutes` is the viable-effort floor for negotiation (Slice I);
    None → a default of max(15, minutes//4) applies at plan time.
    """
    cleaned = name.strip()
    if not cleaned:
        raise ValueError("Activity name cannot be empty.")
    if minutes_per_day <= 0:
        raise ValueError("Minutes per day must be positive.")
    if min_minutes is not None and not 0 < min_minutes <= minutes_per_day:
        raise ValueError("Minimum must be between 1 and the daily minutes.")
    if _find_by_name(db, cleaned) is not None:
        raise ValueError(f"'{cleaned}' already exists — /remove it first to change it.")
    activity = DailyActivity(
        name=cleaned, minutes_per_day=minutes_per_day, min_minutes_per_day=min_minutes
    )
    db.add(activity)
    db.commit()
    return activity


def remove_activity(db: Session, name: str) -> bool:
    """Delete a goal (case-insensitive); returns False if it didn't exist."""
    row = _find_by_name(db, name)
    if row is None:
        return False
    db.delete(row)
    db.commit()
    return True


def plan_for_day(db: Session, day: date) -> ActivityPlan:
    """Deterministic plan for one day: classes + gaps + goals → sessions.

    Negotiated (Slice I): a goal that can't fit in full is renegotiated to
    its viable floor; a busy day (>= 5 classes) scales every goal to 50%.
    Includes the end-of-day window (last class → 22:00) so a 4h goal can
    actually be placed; anything that still doesn't fit is reported.
    """
    entries = entries_for_date(db, day)
    gaps = find_gaps(slots_for_entries(entries), min_gap_minutes=0)
    goals = [
        ActivityGoal(
            a.name, a.minutes_per_day, min_minutes=_effective_minimum(a)
        )
        for a in list_activities(db)
    ]
    last_class_end = entries[-1].end if entries else None
    scale = BUSY_DAY_SCALE if len(entries) >= BUSY_CLASS_THRESHOLD else 1.0
    return fit_negotiated(gaps, goals, last_class_end=last_class_end, scale=scale)


def _effective_minimum(activity: DailyActivity) -> int:
    """The goal's viable floor: explicit value, else a sensible default."""
    if activity.min_minutes_per_day is not None:
        return activity.min_minutes_per_day
    return default_minimum_minutes(activity.minutes_per_day)
