"""Drive the Telegram command handlers through fake updates.

bot/handlers.py is the thin, previously-untested glue between Telegram and
the services. These tests push every command through a fake Update/Context
against in-memory SQLite, so the whole command layer runs without network.
"""

import asyncio
from datetime import date, datetime, time, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.config import settings
from bot import handlers, messages
from models import academic, activity, bot, calendar  # noqa: F401 — register tables
from models.academic import (
    AttendanceLog,
    AttendanceStatus,
    DayOfWeek,
    Subject,
    SubjectCoverage,
    TimetableSlot,
)
from models.base import Base


class _Reply:
    def __bool__(self):
        return True


class FakeMessage:
    def __init__(self):
        self.sent_text = None
        self.sent_document = None
        self.sent_caption = None

    async def reply_text(self, text, **kwargs):
        self.sent_text = text
        return _Reply()

    async def reply_document(self, document=None, caption=None, **kwargs):
        self.sent_document = document
        self.sent_caption = caption
        return _Reply()


class FakeQuery:
    def __init__(self, data, chat_id=1):
        self.data = data
        self.message = SimpleNamespace(chat=SimpleNamespace(id=chat_id))
        self.answered = False
        self.edited_text = None

    async def answer(self, *args, **kwargs):
        self.answered = True

    async def edit_message_text(self, text, **kwargs):
        self.edited_text = text


class FakeContext:
    def __init__(self, args=None):
        self.args = args or []


def make_update(args=None, data=None, chat_id=1):
    msg = FakeMessage()
    return SimpleNamespace(
        effective_user=SimpleNamespace(id=1),
        effective_chat=SimpleNamespace(id=chat_id),
        effective_message=msg,
        message=msg,
        callback_query=FakeQuery(data, chat_id) if data else None,
    )


def run(coro):
    return asyncio.run(coro)


@pytest.fixture()
def db(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    monkeypatch.setattr(handlers, "SessionLocal", Session)
    monkeypatch.setattr(settings, "ALLOWED_CHAT_IDS", [1])
    return Session


def seed_subject(session, name="DBMS", code="DBMS301", present=0, absent=0):
    """One log per date — attendance has a (subject_id, date) unique key."""
    subj = Subject(name=name, code=code, target_attendance_percentage=75.0)
    session.add(subj)
    session.flush()
    base = date(2026, 1, 1)
    for i in range(present):
        session.add(
            AttendanceLog(subject_id=subj.id, date=base + timedelta(days=i), status=AttendanceStatus.PRESENT)
        )
    for i in range(absent):
        session.add(
            AttendanceLog(subject_id=subj.id, date=base + timedelta(days=present + i), status=AttendanceStatus.ABSENT)
        )
    session.commit()
    return subj


class TestBasicCommands:
    def test_start(self, db):
        u = make_update()
        run(handlers.start(u, FakeContext()))
        assert u.effective_message.sent_text == messages.WELCOME_TEXT

    def test_report_empty(self, db):
        u = make_update()
        run(handlers.report(u, FakeContext()))
        assert "No attendance data yet" in u.effective_message.sent_text

    def test_report_with_data(self, db):
        with db() as session:
            seed_subject(session, present=3, absent=1)
        u = make_update()
        run(handlers.report(u, FakeContext()))
        assert "DBMS" in u.effective_message.sent_text

    def test_status(self, db):
        u = make_update()
        run(handlers.status(u, FakeContext()))
        assert "now" in u.effective_message.sent_text.lower()

    def test_silent_on_off_query(self, db):
        u = make_update()
        run(handlers.silent(u, FakeContext(["on"])))
        assert "paused" in u.effective_message.sent_text.lower()
        u2 = make_update()
        run(handlers.silent(u2, FakeContext(["off"])))
        assert "resumed" in u2.effective_message.sent_text.lower()
        u3 = make_update()
        run(handlers.silent(u3, FakeContext([])))
        assert "currently" in u3.effective_message.sent_text.lower()

    def test_cancel(self, db):
        u = make_update()
        run(handlers.cancel(u, FakeContext()))
        assert u.effective_message.sent_text == messages.scan_cancelled_text()

    def test_not_authorized(self, db, monkeypatch):
        monkeypatch.setattr(settings, "ALLOWED_CHAT_IDS", [999])
        u = make_update()
        run(handlers.start(u, FakeContext()))
        assert "allowlist" in u.effective_message.sent_text.lower()


class TestAskAndWhy:
    def test_ask_usage(self, db):
        u = make_update()
        run(handlers.ask(u, FakeContext([])))
        assert "Usage: /ask" in u.effective_message.sent_text

    def test_ask_answer(self, db, monkeypatch):
        async def fake_answer(question, world_state, history=None):
            return "fake answer"
        monkeypatch.setattr(handlers, "answer_question", fake_answer)
        u = make_update(["which", "subject"])
        run(handlers.ask(u, FakeContext(["which", "subject"])))
        assert u.effective_message.sent_text == "fake answer"

    def test_why_no_arg(self, db):
        u = make_update()
        run(handlers.why(u, FakeContext([])))
        assert "Usage: /why" in u.effective_message.sent_text

    def test_why_unknown_subject(self, db):
        u = make_update(["Nope"])
        run(handlers.why(u, FakeContext(["Nope"])))
        assert "No subject matching" in u.effective_message.sent_text

    def test_why_template(self, db, monkeypatch):
        async def fake_explain(*args, **kwargs):
            return "template answer"
        monkeypatch.setattr(handlers, "explain_attendance", fake_explain)
        with db() as session:
            seed_subject(session, present=3, absent=1)
        u = make_update(["DBMS"])
        run(handlers.why(u, FakeContext(["DBMS"])))
        assert u.effective_message.sent_text == "template answer"


class TestActivities:
    def test_add_usage(self, db):
        u = make_update()
        run(handlers.add_activity(u, FakeContext([])))
        assert "Usage: /add" in u.effective_message.sent_text

    def test_add_with_floor(self, db):
        u = make_update(["DSA", "4h", "min", "1h"])
        run(handlers.add_activity(u, FakeContext(["DSA", "4h", "min", "1h"])))
        assert "DSA" in u.effective_message.sent_text
        assert "scaled down" not in u.effective_message.sent_text

    def test_activities_and_remove(self, db):
        run(handlers.add_activity(make_update(["DSA", "4h"]), FakeContext(["DSA", "4h"])))
        u = make_update()
        run(handlers.activities(u, FakeContext()))
        assert "DSA" in u.effective_message.sent_text
        u2 = make_update(["DSA"])
        run(handlers.remove_activity(u2, FakeContext(["DSA"])))
        assert "removed" in u2.effective_message.sent_text.lower()

    def test_remove_missing(self, db):
        u = make_update(["Nope"])
        run(handlers.remove_activity(u, FakeContext(["Nope"])))
        assert "No daily goal" in u.effective_message.sent_text


class TestEdit:
    def test_edit_list_empty(self, db):
        u = make_update()
        run(handlers.edit(u, FakeContext()))
        assert "No timetable slots yet" in u.effective_message.sent_text

    def test_edit_list_with_slots(self, db):
        with db() as session:
            subj = seed_subject(session)
            session.add(
                TimetableSlot(subject_id=subj.id, day_of_week=DayOfWeek.MONDAY,
                              start_time=time(9, 0), end_time=time(9, 55), room_number="R-101")
            )
            session.commit()
        u = make_update()
        run(handlers.edit(u, FakeContext()))
        assert "DBMS" in u.effective_message.sent_text
        assert "R-101" in u.effective_message.sent_text

    def test_edit_set(self, db):
        with db() as session:
            seed_subject(session)
        u = make_update(["mon", "09:00-09:55", "DBMS", "R-101"])
        run(handlers.edit(u, FakeContext(["mon", "09:00-09:55", "DBMS", "R-101"])))
        assert "set" in u.effective_message.sent_text.lower()

    def test_edit_set_unknown_subject(self, db):
        u = make_update(["mon", "09:00-09:55", "Nope"])
        run(handlers.edit(u, FakeContext(["mon", "09:00-09:55", "Nope"])))
        assert "Unknown subject" in u.effective_message.sent_text

    def test_edit_del_and_clear(self, db):
        with db() as session:
            subj = seed_subject(session)
            session.add(
                TimetableSlot(subject_id=subj.id, day_of_week=DayOfWeek.MONDAY,
                              start_time=time(9, 0), end_time=time(9, 55))
            )
            session.commit()
        u = make_update(["del", "mon", "09:00"])
        run(handlers.edit(u, FakeContext(["del", "mon", "09:00"])))
        assert "Removed" in u.effective_message.sent_text
        u2 = make_update(["clear"])
        run(handlers.edit(u2, FakeContext(["clear"])))
        assert "Cleared" in u2.effective_message.sent_text

    def test_edit_usage(self, db):
        u = make_update(["nonsense"])
        run(handlers.edit(u, FakeContext(["nonsense"])))
        assert "Usage" in u.effective_message.sent_text


class TestExams:
    def test_exam_add_list_del(self, db):
        with db() as session:
            seed_subject(session)
        u = make_update(["add", "DBMS", "2026-11-10", "Endsem"])
        run(handlers.exam(u, FakeContext(["add", "DBMS", "2026-11-10", "Endsem"])))
        assert "Endsem" in u.effective_message.sent_text
        u2 = make_update()
        run(handlers.exam(u2, FakeContext()))
        assert "Endsem" in u2.effective_message.sent_text
        u3 = make_update(["del", "DBMS"])
        run(handlers.exam(u3, FakeContext(["del", "DBMS"])))
        assert "Removed" in u3.effective_message.sent_text

    def test_exam_add_unknown(self, db):
        u = make_update(["add", "Nope", "2026-11-10"])
        run(handlers.exam(u, FakeContext(["add", "Nope", "2026-11-10"])))
        assert "Unknown subject" in u.effective_message.sent_text

    def test_exam_usage(self, db):
        u = make_update(["add"])
        run(handlers.exam(u, FakeContext(["add"])))
        assert "Usage:" in u.effective_message.sent_text
        assert "/exam add" in u.effective_message.sent_text


class TestCalendar:
    def test_calendar_add_list_del(self, db):
        u = make_update(["add", "2026-08-15", "Independence", "Day"])
        run(handlers.calendar(u, FakeContext(["add", "2026-08-15", "Independence", "Day"])))
        assert "Independence Day" in u.effective_message.sent_text
        u2 = make_update()
        run(handlers.calendar(u2, FakeContext()))
        assert "Independence Day" in u2.effective_message.sent_text
        u3 = make_update(["del", "2026-08-15", "Independence", "Day"])
        run(handlers.calendar(u3, FakeContext(["del", "2026-08-15", "Independence", "Day"])))
        assert "Removed" in u3.effective_message.sent_text

    def test_calendar_add_bad_date(self, db):
        u = make_update(["add", "bad-date", "Title"])
        run(handlers.calendar(u, FakeContext(["add", "bad-date", "Title"])))
        assert "Usage:" in u.effective_message.sent_text


class TestExport:
    def test_export_empty(self, db):
        u = make_update()
        run(handlers.export(u, FakeContext()))
        assert u.effective_message.sent_text == messages.export_empty_text()


class TestSyllabus:
    def test_syllabus_set_list(self, db):
        with db() as session:
            seed_subject(session)
        u = make_update(["DBMS", "18/25"])
        run(handlers.syllabus(u, FakeContext(["DBMS", "18/25"])))
        assert "72%" in u.effective_message.sent_text
        u2 = make_update()
        run(handlers.syllabus(u2, FakeContext()))
        assert "DBMS" in u2.effective_message.sent_text

    def test_syllabus_usage(self, db):
        u = make_update(["garbage"])
        run(handlers.syllabus(u, FakeContext(["garbage"])))
        assert "Usage:" in u.effective_message.sent_text


class TestDigest:
    def test_digest(self, db):
        u = make_update()
        run(handlers.digest(u, FakeContext()))
        assert "Weekly digest" in u.effective_message.sent_text


class TestCallbacks:
    def test_log_callback(self, db):
        with db() as session:
            seed_subject(session)
        u = make_update(data="log:DBMS301:2026-08-03:PRESENT")
        run(handlers.handle_callback(u, FakeContext()))
        assert u.callback_query.answered
        assert "Logged: DBMS" in u.callback_query.edited_text

    def test_gap_callback_start(self, db):
        # The start time contains a colon — regression test for the split bug.
        u = make_update(data="gap:2026-08-03:10:00:DO")
        run(handlers.handle_callback(u, FakeContext()))
        assert u.callback_query.answered
        assert "go get it" in u.callback_query.edited_text.lower()

    def test_scan_callback_expired(self, db):
        u = make_update(data="scan:apply")
        run(handlers.handle_callback(u, FakeContext()))
        assert "expired" in u.callback_query.edited_text.lower()

    def test_calscan_callback_expired(self, db):
        u = make_update(data="calscan:apply")
        run(handlers.handle_callback(u, FakeContext()))
        assert "expired" in u.callback_query.edited_text.lower()

    def test_gap_callback_skip(self, db):
        u = make_update(data="gap:2026-08-03:10:00:SKIP")
        run(handlers.handle_callback(u, FakeContext()))
        assert "Skipped" in u.callback_query.edited_text

    def test_unknown_callback_prefix(self, db):
        u = make_update(data="bogus:1:2:3")
        run(handlers.handle_callback(u, FakeContext()))
        assert u.callback_query.edited_text is None
