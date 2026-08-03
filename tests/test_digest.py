from datetime import date, time

from bot import messages
from models.academic import AttendanceLog, AttendanceStatus, DayOfWeek, Subject, TimetableSlot
from models.calendar import CalendarEvent
from services.digest_service import build_weekly_digest


def _add_subject(db, code="CS-3001", name="DBMS"):
    subject = Subject(name=name, code=code)
    db.add(subject)
    db.flush()
    return subject


class TestWeeklyDigest:
    def test_counts_scheduled_and_logged(self, db):
        subject = _add_subject(db)
        for day in (DayOfWeek.MONDAY, DayOfWeek.WEDNESDAY):
            db.add(
                TimetableSlot(
                    subject_id=subject.id, day_of_week=day, start_time=time(9, 0), end_time=time(10, 0)
                )
            )
        db.add(
            AttendanceLog(subject_id=subject.id, date=date(2026, 8, 3), status=AttendanceStatus.PRESENT)
        )
        db.add(
            AttendanceLog(subject_id=subject.id, date=date(2026, 8, 5), status=AttendanceStatus.ABSENT)
        )
        db.flush()
        digest = build_weekly_digest(db, today=date(2026, 8, 6))  # Thursday
        assert digest.week_start == date(2026, 8, 3)
        assert digest.week_end == date(2026, 8, 9)
        entry = digest.subjects[0]
        assert entry.scheduled == 2 and entry.present == 1 and entry.absent == 1

    def test_next_week_preview(self, db):
        subject = _add_subject(db)
        for day in (DayOfWeek.MONDAY, DayOfWeek.MONDAY, DayOfWeek.FRIDAY):
            db.add(
                TimetableSlot(
                    subject_id=subject.id, day_of_week=day, start_time=time(9, 0), end_time=time(10, 0)
                )
            )
        db.flush()
        digest = build_weekly_digest(db, today=date(2026, 8, 6))
        assert digest.next_week_total == 3
        assert digest.next_week_busiest == ("Monday", 2)

    def test_upcoming_events(self, db):
        db.add(
            CalendarEvent(event_date=date(2026, 8, 15), title="Independence Day", kind="HOLIDAY")
        )
        db.flush()
        digest = build_weekly_digest(db, today=date(2026, 8, 6))
        assert len(digest.upcoming_events) == 1
        assert digest.upcoming_events[0].title == "Independence Day"

    def test_renders_text(self, db):
        _add_subject(db)
        digest = build_weekly_digest(db, today=date(2026, 8, 6))
        text = messages.weekly_digest_text(digest)
        assert "Weekly digest" in text
        assert "Next week:" in text

    def test_renders_scheduled_and_risk(self, db):
        subject = _add_subject(db)
        db.add(
            TimetableSlot(
                subject_id=subject.id, day_of_week=DayOfWeek.MONDAY, start_time=time(9, 0), end_time=time(10, 0)
            )
        )
        db.add(
            AttendanceLog(subject_id=subject.id, date=date(2026, 8, 3), status=AttendanceStatus.PRESENT)
        )
        db.flush()
        digest = build_weekly_digest(db, today=date(2026, 8, 6))
        text = messages.weekly_digest_text(digest)
        assert "DBMS: 1 classes" in text
        assert "1 present / 0 absent (100%)" in text
