"""Pure CSV rendering for attendance export.

Deterministic formatting only — the caller loads the rows. The csv module
handles quoting (commas, quotes, newlines in notes) so the export is always
a valid spreadsheet.
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class AttendanceRow:
    date: date
    subject: str
    code: str
    status: str
    notes: str | None


def attendance_csv(rows: list[AttendanceRow]) -> str:
    """Render rows as CSV (header + one line per row, newest date first).

    `rows` are sorted here so the file is stable regardless of load order.
    """
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(["date", "subject", "code", "status", "notes"])
    for row in sorted(rows, key=lambda r: (r.date, r.subject), reverse=True):
        writer.writerow([row.date.isoformat(), row.subject, row.code, row.status, row.notes or ""])
    return out.getvalue()
