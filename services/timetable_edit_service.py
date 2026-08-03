"""DB bridge for manual timetable editing (/edit) — the fix-a-single-slot
alternative to re-scanning a photo (which replaces the whole timetable).

Thin layer: upsert/delete/clear/list `TimetableSlot`s with validation
(known subject, start < end, no overlaps with other slots that day).
"""

from __future__ import annotations

from datetime import time

from sqlalchemy.orm import Session

from models.academic import DayOfWeek, TimetableSlot
from services.attendance_service import find_subject


def upsert_slot(
    db: Session,
    day: DayOfWeek,
    start: time,
    end: time,
    subject_arg: str,
    room: str | None = None,
    is_lab: bool = False,
) -> TimetableSlot:
    """Create or replace the slot at (day, start). Raises ValueError on
    unknown subject, start >= end, or an overlap with another slot that day."""
    subject = find_subject(db, subject_arg)
    if subject is None:
        raise ValueError(
            f"Unknown subject '{subject_arg}' — use /report to see known subjects."
        )
    if start >= end:
        raise ValueError(f"Slot start must be before end, got {start} - {end}.")

    existing = (
        db.query(TimetableSlot).filter_by(day_of_week=day, start_time=start).first()
    )
    for other in db.query(TimetableSlot).filter_by(day_of_week=day).all():
        if other is existing:
            continue
        if other.start_time < end and start < other.end_time:
            raise ValueError(
                f"Overlaps {other.subject.name} "
                f"({other.start_time.strftime('%H:%M')}-{other.end_time.strftime('%H:%M')}) "
                f"on {day.value}."
            )

    if existing is None:
        existing = TimetableSlot(
            subject_id=subject.id,
            day_of_week=day,
            start_time=start,
            end_time=end,
            room_number=room,
            is_lab=is_lab,
        )
        db.add(existing)
    else:
        existing.subject_id = subject.id
        existing.end_time = end
        existing.room_number = room
        existing.is_lab = is_lab
    db.commit()
    return existing


def delete_slot(db: Session, day: DayOfWeek, start: time) -> bool:
    """Delete the slot at (day, start). Returns False if it didn't exist."""
    row = (
        db.query(TimetableSlot).filter_by(day_of_week=day, start_time=start).first()
    )
    if row is None:
        return False
    db.delete(row)
    db.commit()
    return True


def clear_timetable(db: Session) -> int:
    """Delete every timetable slot; returns how many were removed."""
    count = db.query(TimetableSlot).delete()
    db.commit()
    return count


def list_slots(db: Session) -> list[TimetableSlot]:
    """All slots ordered by day then start time (subject loaded)."""
    _DAY_ORDER = {
        DayOfWeek.MONDAY: 0,
        DayOfWeek.TUESDAY: 1,
        DayOfWeek.WEDNESDAY: 2,
        DayOfWeek.THURSDAY: 3,
        DayOfWeek.FRIDAY: 4,
        DayOfWeek.SATURDAY: 5,
        DayOfWeek.SUNDAY: 6,
    }
    return sorted(
        db.query(TimetableSlot).all(),
        key=lambda s: (_DAY_ORDER[s.day_of_week], s.start_time),
    )
