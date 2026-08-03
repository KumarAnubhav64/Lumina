"""Regression tests for the REST endpoints in app/main.py.

The endpoints are called directly (no HTTP) against an in-memory SQLite DB
by patching the `SessionLocal` the app module uses. These cover a real bug:
`/api/timetable/slots` and `/api/syllabus` built their payloads *after* the
session closed, so touching the lazy `slot.subject` / `subject` relationship
raised `DetachedInstanceError` → HTTP 500 (seen live on the deployed app).
"""

import datetime

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from models import academic, activity, bot, calendar  # noqa: F401 — register tables
from models.academic import DayOfWeek, Subject, SubjectCoverage, TimetableSlot
from models.base import Base


@pytest.fixture()
def db_session(monkeypatch):
    """Point app.main.SessionLocal at a fresh in-memory SQLite."""
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    monkeypatch.setattr("app.main.SessionLocal", Session)
    return Session


def _add_subject(db, name="DBMS", code="DBMS301"):
    subj = Subject(name=name, code=code, target_attendance_percentage=75.0)
    db.add(subj)
    db.flush()
    return subj


class TestTimetableSlotsEndpoint:
    def test_empty(self, db_session):
        from app.main import timetable_slots_list

        assert timetable_slots_list() == {"slots": []}

    def test_returns_slots_with_subject(self, db_session):
        from app.main import timetable_slots_list

        with db_session() as db:
            subj = _add_subject(db)
            db.add(
                TimetableSlot(
                    subject_id=subj.id,
                    day_of_week=DayOfWeek.MONDAY,
                    start_time=datetime.time(9, 0),
                    end_time=datetime.time(9, 55),
                    room_number="R-101",
                    is_lab=False,
                )
            )
            db.commit()

        # Previously raised DetachedInstanceError (lazy slot.subject after close).
        result = timetable_slots_list()
        assert len(result["slots"]) == 1
        slot = result["slots"][0]
        assert slot["day"] == "MONDAY"
        assert slot["start"] == "09:00:00"
        assert slot["end"] == "09:55:00"
        assert slot["subject"] == "DBMS"
        assert slot["code"] == "DBMS301"
        assert slot["room"] == "R-101"
        assert slot["is_lab"] is False


class TestSyllabusEndpoint:
    def test_empty(self, db_session):
        from app.main import syllabus_list

        assert syllabus_list() == {"subjects": []}

    def test_returns_coverage(self, db_session):
        from app.main import syllabus_list

        with db_session() as db:
            subj = _add_subject(db)
            db.add(SubjectCoverage(subject_id=subj.id, covered_topics=18, total_topics=25))
            db.commit()

        # Previously raised DetachedInstanceError (detached Subject after close).
        result = syllabus_list()
        assert len(result["subjects"]) == 1
        row = result["subjects"][0]
        assert row["code"] == "DBMS301"
        assert row["name"] == "DBMS"
        assert row["covered"] == 18
        assert row["total"] == 25
        assert row["status"] in ("AHEAD", "ON_TRACK", "BEHIND")
