"""DB → pure-logic bridge for attendance.

Loads attendance rows from the database and feeds them into the pure
functions in `logic.attendance`. No business logic lives here.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.orm import Session

from logic.attendance import AttendanceSnapshot, attendance_snapshot
from models.academic import AttendanceLog, AttendanceStatus, Subject


@dataclass(frozen=True)
class SubjectRisk:
    """A subject and its attendance snapshot, ready for API/CLI output."""

    code: str
    name: str
    snapshot: AttendanceSnapshot


def find_subject(db: Session, arg: str) -> Subject | None:
    """Case-insensitive match of a subject by name or code."""
    needle = arg.strip().lower()
    return next(
        (
            s
            for s in db.query(Subject).all()
            if s.name.lower() == needle or s.code.lower() == needle
        ),
        None,
    )


def set_target_all(db: Session, target: float) -> int:
    """Apply the same target attendance % to every subject; returns count updated."""
    if not 1 <= target <= 100:
        raise ValueError("target must be between 1 and 100")
    subjects = list(db.query(Subject).all())
    for subject in subjects:
        subject.target_attendance_percentage = target
    db.commit()
    return len(subjects)



def counts_for_subject(db: Session, subject: Subject) -> tuple[int, int]:
    """(present, held) — held counts PRESENT + ABSENT only; CANCELLED/EXCUSED don't count."""
    logs = db.query(AttendanceLog).filter(AttendanceLog.subject_id == subject.id).all()
    present = sum(1 for log in logs if log.status == AttendanceStatus.PRESENT)
    absent = sum(1 for log in logs if log.status == AttendanceStatus.ABSENT)
    return present, present + absent


def risk_report(db: Session) -> list[SubjectRisk]:
    """One SubjectRisk per subject that has attendance data, ordered by name."""
    report: list[SubjectRisk] = []
    for subject in db.query(Subject).order_by(Subject.name).all():
        present, held = counts_for_subject(db, subject)
        if held == 0:
            continue  # subject has no attendance data yet
        report.append(
            SubjectRisk(
                code=subject.code,
                name=subject.name,
                snapshot=attendance_snapshot(
                    present, held, target=subject.target_attendance_percentage
                ),
            )
        )
    return report
