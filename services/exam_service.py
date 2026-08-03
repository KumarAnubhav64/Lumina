"""DB bridge for exams + countdowns.

Thin layer: loads exam rows and the subject's per-weekday class counts,
feeds them to the pure math in `logic.exams`, and returns display-ready
`ExamCountdown`s. No business logic beyond validation.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from sqlalchemy.orm import Session

from app.time import today as local_today
from logic.exams import class_instances_between, days_until
from models.academic import DayOfWeek, Exam, TimetableSlot
from services.attendance_service import find_subject

_DAY_TO_ISO = {
    DayOfWeek.MONDAY: 1,
    DayOfWeek.TUESDAY: 2,
    DayOfWeek.WEDNESDAY: 3,
    DayOfWeek.THURSDAY: 4,
    DayOfWeek.FRIDAY: 5,
    DayOfWeek.SATURDAY: 6,
    DayOfWeek.SUNDAY: 7,
}


@dataclass(frozen=True)
class ExamCountdown:
    """An exam with its deterministic countdown, ready for API/CLI output."""

    subject_name: str
    code: str
    exam_date: date
    label: str | None
    days_until: int
    classes_remaining: int


def add_exam(
    db: Session, subject_arg: str, exam_date: date, label: str | None = None
) -> Exam:
    """Create an exam. Raises ValueError on unknown subject or duplicate."""
    subject = find_subject(db, subject_arg)
    if subject is None:
        raise ValueError(
            f"Unknown subject '{subject_arg}' — use /report to see known subjects."
        )
    cleaned_label = label.strip() if label else None
    dup = (
        db.query(Exam)
        .filter_by(subject_id=subject.id, exam_date=exam_date, label=cleaned_label)
        .first()
    )
    if dup is not None:
        raise ValueError(
            f"'{subject.name}' already has an exam on {exam_date.isoformat()}."
        )
    exam = Exam(subject_id=subject.id, exam_date=exam_date, label=cleaned_label)
    db.add(exam)
    db.commit()
    return exam


def remove_exam(db: Session, subject_arg: str, label: str | None = None) -> bool:
    """Delete the first exam matching subject (and optional label). Returns False if none."""
    subject = find_subject(db, subject_arg)
    if subject is None:
        return False
    query = db.query(Exam).filter(Exam.subject_id == subject.id)
    if label and label.strip():
        query = query.filter(Exam.label == label.strip())
    exam = query.order_by(Exam.exam_date).first()
    if exam is None:
        return False
    db.delete(exam)
    db.commit()
    return True


def list_exams(db: Session, today: date | None = None) -> list[ExamCountdown]:
    """All exams ordered by date, with deterministic countdown fields."""
    today = today or local_today()
    out: list[ExamCountdown] = []
    for exam in db.query(Exam).order_by(Exam.exam_date).all():
        subject = exam.subject
        weekday_counts = _weekday_counts_for_subject(db, subject.id)
        out.append(
            ExamCountdown(
                subject_name=subject.name,
                code=subject.code,
                exam_date=exam.exam_date,
                label=exam.label,
                days_until=days_until(exam.exam_date, today),
                classes_remaining=class_instances_between(
                    weekday_counts, today, exam.exam_date
                ),
            )
        )
    return out


def _weekday_counts_for_subject(db: Session, subject_id: int) -> dict[int, int]:
    """ISO weekday → number of weekly classes for one subject."""
    counts: dict[int, int] = {}
    rows = db.query(TimetableSlot).filter(TimetableSlot.subject_id == subject_id).all()
    for row in rows:
        iso = _DAY_TO_ISO[row.day_of_week]
        counts[iso] = counts.get(iso, 0) + 1
    return counts
