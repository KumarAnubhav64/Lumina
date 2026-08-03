import csv
import io
from datetime import date

from logic.export import AttendanceRow, attendance_csv


class TestAttendanceCsv:
    def test_header_and_rows_newest_first(self):
        rows = [
            AttendanceRow(date(2026, 8, 3), "DBMS", "CS-3001", "PRESENT", None),
            AttendanceRow(date(2026, 8, 4), "DSA", "CS-3007", "ABSENT", None),
        ]
        text = attendance_csv(rows)
        parsed = list(csv.reader(io.StringIO(text)))
        assert parsed[0] == ["date", "subject", "code", "status", "notes"]
        assert parsed[1][0] == "2026-08-04"  # newest first
        assert parsed[2][0] == "2026-08-03"

    def test_quotes_commas_in_notes(self):
        text = attendance_csv(
            [AttendanceRow(date(2026, 8, 4), "DSA", "CS", "ABSENT", 'note, "quoted"')]
        )
        assert '"note, ""quoted"""' in text

    def test_empty_rows(self):
        assert attendance_csv([]) == "date,subject,code,status,notes\n"
