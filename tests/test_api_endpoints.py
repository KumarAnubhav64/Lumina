"""Regression tests for the REST endpoints in app/main.py.

The endpoints are called directly (no HTTP) against an in-memory SQLite DB
by patching the `SessionLocal` the app module uses. These cover a real bug:
`/api/timetable/slots` and `/api/syllabus` built their payloads *after* the
session closed, so touching the lazy `slot.subject` / `subject` relationship
raised `DetachedInstanceError` → HTTP 500 (seen live on the deployed app).
"""

import asyncio
import datetime

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import io
import zipfile

import app.main as api
from models import academic, activity, bot, calendar  # noqa: F401 — register tables
from models.idea import Idea
from models.academic import (
    AttendanceLog,
    AttendanceStatus,
    DayOfWeek,
    Subject,
    SubjectCoverage,
    TimetableSlot,
)
from models.base import Base


@pytest.fixture()
def db_session(monkeypatch):
    """Point app.main.SessionLocal at a fresh in-memory SQLite."""
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    monkeypatch.setattr(api, "SessionLocal", Session)
    return Session


def _add_subject(db, name="DBMS", code="DBMS301"):
    subj = Subject(name=name, code=code, target_attendance_percentage=75.0)
    db.add(subj)
    db.commit()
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

    def test_set_coverage(self, db_session):
        with db_session() as db:
            _add_subject(db)
        result = api.syllabus_set(api.SyllabusRequest(subject="DBMS", covered=18, total=25))
        assert result["name"] == "DBMS"
        assert result["status"] in ("AHEAD", "ON_TRACK", "BEHIND")

    def test_set_coverage_persists_and_lists(self, db_session):
        with db_session() as db:
            _add_subject(db)
        api.syllabus_set(api.SyllabusRequest(subject="DBMS", covered=18, total=25))
        listed = api.syllabus_list()["subjects"]
        assert listed[0]["covered"] == 18
        assert listed[0]["total"] == 25

    def test_set_coverage_unknown_subject(self, db_session):
        with pytest.raises(Exception) as exc:
            api.syllabus_set(api.SyllabusRequest(subject="Nope", covered=1, total=2))
        assert "Unknown subject" in str(exc.value)


class TestActivityEndpoints:
    def test_create_list_delete(self, db_session):
        result = api.activities_create(api.ActivityRequest(name="DSA", minutes_per_day=240))
        assert result["name"] == "DSA"
        listed = api.activities_list()
        assert listed["activities"][0]["name"] == "DSA"
        assert api.activities_delete("DSA") == {"deleted": "DSA"}

    def test_create_bad_duration(self, db_session):
        with pytest.raises(Exception) as exc:
            api.activities_create(api.ActivityRequest(name="DSA", minutes_per_day=0))
        assert "minutes" in str(exc.value).lower() or "daily" in str(exc.value).lower()

    def test_delete_missing(self, db_session):
        with pytest.raises(Exception) as exc:
            api.activities_delete("Nope")
        assert "No daily goal" in str(exc.value)


class TestExamEndpoints:
    def test_create_list_delete(self, db_session):
        with db_session() as db:
            _add_subject(db)
        result = api.exams_create(api.ExamRequest(subject="DBMS", date=datetime.date(2026, 11, 10), label="Endsem"))
        assert result["label"] == "Endsem"
        assert api.exams_list()["exams"][0]["label"] == "Endsem"
        assert api.exams_delete("DBMS") == {"deleted": "DBMS"}

    def test_create_unknown_subject(self, db_session):
        with pytest.raises(Exception) as exc:
            api.exams_create(api.ExamRequest(subject="Nope", date=datetime.date(2026, 11, 10)))
        assert "Unknown subject" in str(exc.value)


class TestCalendarEndpoints:
    def test_create_list_delete(self, db_session):
        result = api.calendar_events_create(
            api.CalendarEventRequest(date=datetime.date(2026, 8, 15), title="Independence Day")
        )
        assert result["title"] == "Independence Day"
        listed = api.calendar_events_list()
        assert listed["events"][0]["title"] == "Independence Day"
        assert api.calendar_events_delete(datetime.date(2026, 8, 15)) == {"deleted": "2026-08-15"}


class TestSlotEndpoints:
    def test_create_list_delete(self, db_session):
        with db_session() as db:
            _add_subject(db)
        result = api.timetable_slots_create(
            api.SlotRequest(day="MONDAY", start="09:00", end="09:55", subject="DBMS", room="R-101")
        )
        assert result["subject"] == "DBMS"
        slots = api.timetable_slots_list()["slots"]
        assert len(slots) == 1 and slots[0]["room"] == "R-101"
        assert api.timetable_slots_delete("MONDAY", "09:00") == {"deleted": "MONDAY 09:00"}

    def test_create_overlap(self, db_session):
        with db_session() as db:
            _add_subject(db)
        api.timetable_slots_create(
            api.SlotRequest(day="MONDAY", start="09:00", end="10:00", subject="DBMS")
        )
        with pytest.raises(Exception) as exc:
            api.timetable_slots_create(
                api.SlotRequest(day="MONDAY", start="09:30", end="10:30", subject="DBMS")
            )
        assert "Overlaps" in str(exc.value)

    def test_create_bad_day(self, db_session):
        with pytest.raises(Exception):
            api.timetable_slots_create(
                api.SlotRequest(day="FUNDAY", start="09:00", end="10:00", subject="DBMS")
            )


class TestIdeasVaultEndpoint:
    def test_empty(self, db_session):
        with pytest.raises(Exception) as exc:
            api.ideas_vault()
        assert "nothing to vault" in str(exc.value)

    def test_returns_zip_with_notes_at_folder_paths(self, db_session):
        with db_session() as db:
            # Same chat id the endpoint resolves when none is passed.
            db.add(
                Idea(
                    chat_id=api._api_chat_id(None),
                    content="build a bot",
                    folder="projects",
                    tags=["project"],
                )
            )
            db.commit()
        resp = api.ideas_vault()
        assert "application/zip" in resp.media_type
        with zipfile.ZipFile(io.BytesIO(resp.body)) as zf:
            names = zf.namelist()
            assert "README.md" in names
            assert "projects/1-build-a-bot.md" in names
            assert 'tags: ["project"]' in zf.read("projects/1-build-a-bot.md").decode()


class TestRecommendEndpoint:
    def test_empty_db_ranks_scan_and_status(self, db_session):
        result = api.api_recommend()
        assert "suggestions" in result and "situation" in result
        commands = [s["command"] for s in result["suggestions"]]
        assert commands[0] == "/timetable scan"  # no timetable
        assert commands[-1] == "/today"
        assert "IDEAS" not in result["situation"]

    def test_priorities_are_sorted(self, db_session):
        result = api.api_recommend()
        priorities = [s["priority"] for s in result["suggestions"]]
        assert priorities == sorted(priorities)


class TestReadEndpoints:
    def test_gaps(self, db_session):
        result = api.timetable_gaps()
        assert "entries" in result and "gaps" in result and "now" in result

    def test_digest(self, db_session):
        result = api.weekly_digest()
        assert "week_start" in result and "subjects" in result

    def test_export(self, db_session):
        resp = api.attendance_export()
        assert "text/csv" in resp.media_type
        assert "subject" in resp.body.decode()

    def test_risk(self, db_session):
        assert api.attendance_risk() == {"subjects": []}


class TestAsyncEndpoints:
    def test_ask(self, db_session, monkeypatch):
        async def fake_answer(question, world_state):
            return "deterministic answer"
        monkeypatch.setattr(api, "answer_question", fake_answer)
        result = asyncio.run(api.api_ask(api.AskRequest(question="hello")))
        assert result["answer"] == "deterministic answer"

    def test_explain(self, db_session, monkeypatch):
        async def fake_explain(*args, **kwargs):
            return "attend"
        monkeypatch.setattr(api, "explain_attendance", fake_explain)
        with db_session() as db:
            subj = _add_subject(db)
            # distinct dates — (subject_id, date) is unique
            for i in range(3):
                db.add(AttendanceLog(subject_id=subj.id, date=datetime.date(2026, 1, 1 + i), status=AttendanceStatus.PRESENT))
            db.add(AttendanceLog(subject_id=subj.id, date=datetime.date(2026, 1, 5), status=AttendanceStatus.ABSENT))
            db.commit()
        result = asyncio.run(api.attendance_explain("DBMS"))
        assert result["explanation"] == "attend"
        assert result["snapshot"]["percentage"] == 75.0
