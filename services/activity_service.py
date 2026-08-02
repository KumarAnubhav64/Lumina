"""DB bridge for daily activity goals + deterministic day planning (Slice H).

Thin layer: loads goals and the day's classes, hands them to the pure
scheduler in `logic.scheduling`. No business rules beyond validation.
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import func
from sqlalchemy.orm import Session

from logic.gaps import find_gaps
from logic.scheduling import ActivityGoal, ActivityPlan, fit_activities
from models.activity import DailyActivity
from services.timetable_service import entries_for_date, slots_for_entries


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


def add_activity(db: Session, name: str, minutes_per_day: int) -> DailyActivity:
    """Create a goal. Raises ValueError on empty name, non-positive minutes,
    or a duplicate name (case-insensitive; change = remove + re-add)."""
    cleaned = name.strip()
    if not cleaned:
        raise ValueError("Activity name cannot be empty.")
    if minutes_per_day <= 0:
        raise ValueError("Minutes per day must be positive.")
    if _find_by_name(db, cleaned) is not None:
        raise ValueError(f"'{cleaned}' already exists — /remove it first to change it.")
    activity = DailyActivity(name=cleaned, minutes_per_day=minutes_per_day)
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

    Includes the end-of-day window (last class → 22:00) so a 4h goal can
    actually be placed; anything that still doesn't fit is reported.
    """
    entries = entries_for_date(db, day)
    gaps = find_gaps(slots_for_entries(entries), min_gap_minutes=0)
    goals = [ActivityGoal(a.name, a.minutes_per_day) for a in list_activities(db)]
    last_class_end = entries[-1].end if entries else None
    return fit_activities(gaps, goals, last_class_end=last_class_end)
