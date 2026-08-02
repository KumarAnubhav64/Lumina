"""DB → pure-logic bridge for the timetable.

Loads timetable rows for a day and maps them to the pure `logic.gaps`
types. No business logic lives here.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, time

from sqlalchemy.orm import Session

from logic.gaps import TimeSlot
from models.academic import DayOfWeek, TimetableSlot

_ISO_TO_DAY: dict[int, DayOfWeek] = {
    1: DayOfWeek.MONDAY,
    2: DayOfWeek.TUESDAY,
    3: DayOfWeek.WEDNESDAY,
    4: DayOfWeek.THURSDAY,
    5: DayOfWeek.FRIDAY,
    6: DayOfWeek.SATURDAY,
    7: DayOfWeek.SUNDAY,
}


@dataclass(frozen=True)
class TimetableEntry:
    """A class on a day with display metadata (subject name, room)."""

    start: time
    end: time
    subject: str
    room: str | None


def weekday_for_date(day: date) -> DayOfWeek:
    """Map a date to its DayOfWeek using ISO weekday (locale-independent)."""
    return _ISO_TO_DAY[day.isoweekday()]


def entries_for_weekday(db: Session, weekday: DayOfWeek) -> list[TimetableEntry]:
    rows = (
        db.query(TimetableSlot)
        .join(TimetableSlot.subject)
        .filter(TimetableSlot.day_of_week == weekday)
        .order_by(TimetableSlot.start_time)
        .all()
    )
    return [
        TimetableEntry(
            start=row.start_time,
            end=row.end_time,
            subject=row.subject.name,
            room=row.room_number,
        )
        for row in rows
    ]


def entries_for_date(db: Session, day: date) -> list[TimetableEntry]:
    return entries_for_weekday(db, weekday_for_date(day))


def slots_for_entries(entries: list[TimetableEntry]) -> list[TimeSlot]:
    """Map service entries to pure-logic TimeSlots for gap detection."""
    return [TimeSlot(e.start, e.end) for e in entries]


def entry_for_slot(entries: list[TimetableEntry], slot: TimeSlot | None) -> TimetableEntry | None:
    """Map a logic TimeSlot back to its TimetableEntry (for subject names)."""
    if slot is None:
        return None
    return next((e for e in entries if e.start == slot.start and e.end == slot.end), None)
