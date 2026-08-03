"""DB bridge for attendance export (CSV).

Loads attendance rows with subject metadata and renders them through the
pure `logic.export` CSV builder — a document the bot can send and the API
can serve. No business logic lives here.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from logic.export import AttendanceRow, attendance_csv
from models.academic import AttendanceLog


def attendance_rows(db: Session) -> list[AttendanceRow]:
    """All attendance logs with subject metadata, newest first."""
    rows = (
        db.query(AttendanceLog)
        .join(AttendanceLog.subject)
        .order_by(AttendanceLog.date.desc())
        .all()
    )
    return [
        AttendanceRow(
            date=row.date,
            subject=row.subject.name,
            code=row.subject.code,
            status=row.status.value,
            notes=row.notes,
        )
        for row in rows
    ]


def attendance_csv_text(db: Session) -> str:
    """The full attendance history as CSV text."""
    return attendance_csv(attendance_rows(db))
