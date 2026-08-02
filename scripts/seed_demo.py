"""Seed Lumina's database with demo data.

Idempotent: wipes and recreates subjects, timetable slots, and attendance
history so the demo always shows the same, explainable numbers.

Run: uv run python scripts/seed_demo.py  (add --yes to skip the confirmation)
"""

import sys
from datetime import date, time, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db import SessionLocal
from models.academic import (
    AttendanceLog,
    AttendanceStatus,
    DayOfWeek,
    Subject,
    TimetableSlot,
)

START_DATE = date(2026, 1, 5)  # a Monday — attendance history builds from here

# (code, name, professor, target_attendance_percentage, present, absent)
# Chosen so the demo shows all three risk tiers:
#   DBMS      30/40 = 75%  (WARNING, cliff: skip 1 -> 3 to recover)
#   DSA       36/40 = 90%  (SAFE)
#   Networks  20/40 = 50%  (CRITICAL)
#   Japanese  15/20 = 75% against an 80% target (CRITICAL — custom target)
SUBJECTS = [
    ("DBMS301", "DBMS", "Prof. Mehta", 75.0, 30, 10),
    ("CS201", "DSA", "Prof. Rao", 75.0, 36, 4),
    ("CS305", "Networks", "Prof. Iyer", 75.0, 20, 20),
    ("LANG101", "Japanese", "Prof. Sato", 80.0, 15, 5),
]

# day -> [(subject code, start, end, room, is_lab)]
WEEK = {
    DayOfWeek.MONDAY: [
        ("DBMS301", time(9, 0), time(10, 0), "R-101", False),
        ("CS201", time(11, 0), time(12, 0), "R-102", False),
        ("CS305", time(14, 0), time(15, 0), "Lab-3", True),
    ],
    DayOfWeek.TUESDAY: [
        ("CS201", time(9, 0), time(10, 30), "R-102", False),
        ("LANG101", time(11, 0), time(11, 50), "L-1", False),
        ("DBMS301", time(14, 0), time(15, 0), "R-101", False),
    ],
    DayOfWeek.WEDNESDAY: [
        ("CS305", time(9, 0), time(10, 0), "R-103", False),
        ("DBMS301", time(11, 30), time(12, 30), "R-101", False),
        ("LANG101", time(13, 0), time(13, 50), "L-1", False),
    ],
    DayOfWeek.THURSDAY: [
        ("CS201", time(9, 0), time(10, 0), "R-102", False),
        ("CS305", time(11, 0), time(12, 0), "Lab-3", True),
    ],
    DayOfWeek.FRIDAY: [
        ("LANG101", time(9, 0), time(9, 50), "L-1", False),
        ("DBMS301", time(10, 0), time(11, 0), "R-101", False),
    ],
}

DAY_TO_ISO = {
    DayOfWeek.MONDAY: 1,
    DayOfWeek.TUESDAY: 2,
    DayOfWeek.WEDNESDAY: 3,
    DayOfWeek.THURSDAY: 4,
    DayOfWeek.FRIDAY: 5,
    DayOfWeek.SATURDAY: 6,
    DayOfWeek.SUNDAY: 7,
}

WEEKDAYS_BY_CODE: dict[str, list[DayOfWeek]] = {}
for day, slots in WEEK.items():
    for code, *_ in slots:
        WEEKDAYS_BY_CODE.setdefault(code, []).append(day)


def attendance_history(code: str, present: int, absent: int) -> list[tuple[date, AttendanceStatus]]:
    """Interleaved PRESENT/ABSENT history on the subject's class days."""
    day_isos = {DAY_TO_ISO[d] for d in WEEKDAYS_BY_CODE[code]}
    history: list[tuple[date, AttendanceStatus]] = []
    present_left, absent_left = present, absent
    cursor = START_DATE
    idx = 0
    while present_left > 0 or absent_left > 0:
        if cursor.isoweekday() in day_isos:
            if absent_left > 0 and (present_left == 0 or idx % 4 == 2):
                history.append((cursor, AttendanceStatus.ABSENT))
                absent_left -= 1
            else:
                history.append((cursor, AttendanceStatus.PRESENT))
                present_left -= 1
            idx += 1
        cursor += timedelta(days=1)
    return history


def seed() -> None:
    if "--yes" not in sys.argv:
        answer = input("This wipes the subjects/timetable/attendance tables. Continue? [y/N] ")
        if answer.strip().lower() != "y":
            print("Aborted.")
            return

    with SessionLocal() as db:
        # Wipe in FK order (children first).
        db.query(AttendanceLog).delete()
        db.query(TimetableSlot).delete()
        db.query(Subject).delete()

        subjects_by_code: dict[str, Subject] = {}
        for code, name, professor, target, _present, _absent in SUBJECTS:
            subject = Subject(
                name=name,
                code=code,
                professor_name=professor,
                target_attendance_percentage=target,
            )
            db.add(subject)
            db.flush()
            subjects_by_code[code] = subject

        for day, slots in WEEK.items():
            for code, start, end, room, is_lab in slots:
                db.add(
                    TimetableSlot(
                        subject_id=subjects_by_code[code].id,
                        day_of_week=day,
                        start_time=start,
                        end_time=end,
                        room_number=room,
                        is_lab=is_lab,
                    )
                )

        for code, _name, _professor, _target, present, absent in SUBJECTS:
            for log_date, status in attendance_history(code, present, absent):
                db.add(
                    AttendanceLog(
                        subject_id=subjects_by_code[code].id,
                        date=log_date,
                        status=status,
                    )
                )

        db.commit()

    print(
        f"Seeded {len(SUBJECTS)} subjects, "
        f"{sum(len(s) for s in WEEK.values())} timetable slots, "
        f"{sum(p + a for *_m, p, a in SUBJECTS)} attendance logs."
    )


if __name__ == "__main__":
    seed()
