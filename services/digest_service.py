"""DB bridge for the weekly digest — a deterministic week-in-review.

Computes: per-subject classes scheduled + logged attendance this week, the
current risk report, a next-week preview (total classes + busiest day), and
upcoming calendar events. Text rendering lives in `bot.messages` so this
module stays free of Telegram imports.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy.orm import Session

from app.time import today as local_today
from logic.exams import class_instances_between
from models.academic import AttendanceLog, AttendanceStatus, DayOfWeek, Subject, TimetableSlot
from models.calendar import CalendarEvent
from services.attendance_service import SubjectRisk, risk_report
from services.calendar_service import upcoming_events

_DAY_TO_ISO = {
    DayOfWeek.MONDAY: 1,
    DayOfWeek.TUESDAY: 2,
    DayOfWeek.WEDNESDAY: 3,
    DayOfWeek.THURSDAY: 4,
    DayOfWeek.FRIDAY: 5,
    DayOfWeek.SATURDAY: 6,
    DayOfWeek.SUNDAY: 7,
}

_ISO_NAMES = {
    1: "Monday", 2: "Tuesday", 3: "Wednesday", 4: "Thursday",
    5: "Friday", 6: "Saturday", 7: "Sunday",
}


@dataclass(frozen=True)
class DigestSubject:
    name: str
    code: str
    scheduled: int  # class instances this week per the timetable
    present: int
    absent: int


@dataclass(frozen=True)
class WeeklyDigest:
    week_start: date
    week_end: date
    subjects: tuple[DigestSubject, ...]
    risk: tuple[SubjectRisk, ...]
    next_week_total: int
    next_week_busiest: tuple[str, int] | None  # (day name, classes)
    upcoming_events: tuple[CalendarEvent, ...]


def _weekday_counts(db: Session, subject_id: int) -> dict[int, int]:
    counts: dict[int, int] = {}
    rows = db.query(TimetableSlot).filter(TimetableSlot.subject_id == subject_id).all()
    for row in rows:
        iso = _DAY_TO_ISO[row.day_of_week]
        counts[iso] = counts.get(iso, 0) + 1
    return counts


def build_weekly_digest(db: Session, today: date | None = None) -> WeeklyDigest:
    """The week containing `today` (Monday..Sunday) recapped deterministically."""
    today = today or local_today()
    week_start = today - timedelta(days=today.weekday())
    week_end = week_start + timedelta(days=6)

    logs = (
        db.query(AttendanceLog)
        .filter(AttendanceLog.date >= week_start, AttendanceLog.date <= week_end)
        .all()
    )
    present_by_subject: dict[int, int] = {}
    absent_by_subject: dict[int, int] = {}
    for log in logs:
        if log.status is AttendanceStatus.PRESENT:
            present_by_subject[log.subject_id] = present_by_subject.get(log.subject_id, 0) + 1
        elif log.status is AttendanceStatus.ABSENT:
            absent_by_subject[log.subject_id] = absent_by_subject.get(log.subject_id, 0) + 1

    subjects: list[DigestSubject] = []
    for subject in db.query(Subject).order_by(Subject.name).all():
        scheduled = class_instances_between(
            _weekday_counts(db, subject.id), week_start, week_end
        )
        subjects.append(
            DigestSubject(
                name=subject.name,
                code=subject.code,
                scheduled=scheduled,
                present=present_by_subject.get(subject.id, 0),
                absent=absent_by_subject.get(subject.id, 0),
            )
        )

    # Next week preview: Monday after this week's Sunday.
    next_start = week_end + timedelta(days=1)
    next_end = next_start + timedelta(days=6)
    all_counts: dict[int, int] = {i: 0 for i in range(1, 8)}
    for slot in db.query(TimetableSlot).all():
        all_counts[_DAY_TO_ISO[slot.day_of_week]] += 1
    next_week_total = class_instances_between(all_counts, next_start, next_end)
    next_week_busiest: tuple[str, int] | None = None
    for iso, count in all_counts.items():
        if count > 0 and (next_week_busiest is None or count > next_week_busiest[1]):
            next_week_busiest = (_ISO_NAMES[iso], count)

    return WeeklyDigest(
        week_start=week_start,
        week_end=week_end,
        subjects=tuple(subjects),
        risk=tuple(risk_report(db)),
        next_week_total=next_week_total,
        next_week_busiest=next_week_busiest,
        upcoming_events=tuple(upcoming_events(db)),
    )
