from datetime import date, time

import pytest

from logic.exams import class_instances_between, days_until
from models.academic import DayOfWeek, Subject, TimetableSlot
from services.exam_service import add_exam, list_exams, remove_exam


def _add_subject(db, code="CS-3001", name="DBMS"):
    subject = Subject(name=name, code=code)
    db.add(subject)
    db.flush()
    return subject


def _add_slots(db, subject, days, start=time(9, 0), end=time(10, 0)):
    for day in days:
        db.add(
            TimetableSlot(subject_id=subject.id, day_of_week=day, start_time=start, end_time=end)
        )
    db.flush()


class TestLogicExams:
    def test_days_until(self):
        today = date(2026, 8, 3)
        assert days_until(date(2026, 8, 10), today) == 7
        assert days_until(date(2026, 8, 3), today) == 0
        assert days_until(date(2026, 8, 1), today) == -2

    def test_class_instances_between_inclusive(self):
        counts = {1: 2, 3: 1}  # Monday x2, Wednesday x1
        start, end = date(2026, 8, 3), date(2026, 8, 9)  # Mon..Sun
        assert class_instances_between(counts, start, end) == 3

    def test_class_instances_empty_range(self):
        assert class_instances_between({1: 5}, date(2026, 8, 9), date(2026, 8, 3)) == 0


class TestExamService:
    def test_add_and_list_with_countdown(self, db):
        subject = _add_subject(db)
        _add_slots(db, subject, [DayOfWeek.MONDAY, DayOfWeek.WEDNESDAY])
        add_exam(db, "DBMS", date(2026, 8, 10), "Midterm")
        exams = list_exams(db, today=date(2026, 8, 3))
        assert len(exams) == 1
        exam = exams[0]
        assert exam.subject_name == "DBMS" and exam.days_until == 7
        # Mon 8/3 + Wed 8/5 + Mon 8/10 = 3 classes left before the exam.
        assert exam.classes_remaining == 3

    def test_add_unknown_subject_raises(self, db):
        with pytest.raises(ValueError, match="Unknown subject"):
            add_exam(db, "Nope", date(2026, 8, 10))

    def test_add_duplicate_raises(self, db):
        _add_subject(db)
        add_exam(db, "DBMS", date(2026, 8, 10))
        with pytest.raises(ValueError, match="already has an exam"):
            add_exam(db, "DBMS", date(2026, 8, 10))

    def test_remove(self, db):
        _add_subject(db)
        add_exam(db, "DBMS", date(2026, 8, 10), "Midterm")
        assert remove_exam(db, "DBMS") is True
        assert list_exams(db) == []
        assert remove_exam(db, "DBMS") is False

    def test_ordered_by_date(self, db):
        _add_subject(db)
        add_exam(db, "DBMS", date(2026, 12, 1), "Endsem")
        add_exam(db, "DBMS", date(2026, 9, 1), "Midterm")
        exams = list_exams(db, today=date(2026, 8, 3))
        assert [e.exam_date for e in exams] == [date(2026, 9, 1), date(2026, 12, 1)]
