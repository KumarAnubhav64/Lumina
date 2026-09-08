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
from bot import gap_plan_flow, handlers, idea_flow, messages
from models import academic, activity, bot, calendar, idea  # noqa: F401 — register tables
from models.academic import (
    AttendanceLog,
    AttendanceStatus,
    DayOfWeek,
    Subject,
    SubjectCoverage,
    TimetableSlot,
)
from models.activity import DailyActivity
from models.base import Base
from models.calendar import CalendarEvent


class _Reply:
    def __bool__(self):
        return True


class FakeMessage:
    def __init__(self, text=None, photo=None, caption=None, chat_id=1):
        self.chat = SimpleNamespace(id=chat_id)
        self.text = text
        self.photo = photo
        self.caption = caption
        self.sent_text = None
        self.sent_kwargs = None
        self.sent_document = None
        self.sent_caption = None
        self.sent_photo_id = None

    async def reply_text(self, text, **kwargs):
        self.sent_text = text
        self.sent_kwargs = kwargs
        return _Reply()

    async def reply_photo(self, photo=None, caption=None, **kwargs):
        self.sent_photo_id = photo
        self.sent_caption = caption
        return _Reply()

    async def reply_document(self, document=None, caption=None, **kwargs):
        self.sent_document = document
        self.sent_caption = caption
        return _Reply()


class FakeQuery:
    def __init__(self, data, chat_id=1):
        self.data = data
        self.message = FakeMessage(chat_id=chat_id)
        self.answered = False
        self.edited_text = None

    async def answer(self, *args, **kwargs):
        self.answered = True

    async def edit_message_text(self, text, **kwargs):
        self.edited_text = text


class FakeContext:
    def __init__(self, args=None):
        self.args = args or []


def make_update(args=None, data=None, chat_id=1, text=None, photo=None, caption=None):
    msg = FakeMessage(text=text, photo=photo, caption=caption, chat_id=chat_id)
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


def seed_timetable(session, name="DBMS", code="DBMS301"):
    """A subject with one weekly class — what onboarding's timetable gate checks."""
    subj = Subject(name=name, code=code, target_attendance_percentage=75.0)
    session.add(subj)
    session.flush()
    session.add(
        TimetableSlot(
            subject_id=subj.id,
            day_of_week=DayOfWeek.MONDAY,
            start_time=time(9, 0),
            end_time=time(10, 0),
        )
    )
    session.commit()
    return subj


class TestBasicCommands:
    def test_start(self, db):
        # A fresh (empty) DB auto-runs the onboarding wizard instead of the welcome.
        u = make_update()
        run(handlers.start(u, FakeContext()))
        text = u.effective_message.sent_text
        assert messages.onboarding_intro_text() in text
        assert "timetable (required)" in text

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


class TestOnboarding:
    """The /start + /setup wizard: steps, DB verification, resume, finish.

    Each test uses its own chat id so an in-memory capture armed in one test
    can never swallow text meant for another.
    """

    def _tap(self, data, chat_id):
        u = make_update(data=data, chat_id=chat_id)
        run(handlers.handle_callback(u, FakeContext()))
        return u.callback_query

    def test_wizard_walks_all_steps_to_finish(self, db):
        chat = 701
        run(handlers.setup(make_update(chat_id=chat), FakeContext()))

        # Step 1 — timetable is required: Done is refused until a class exists.
        q = self._tap("onb:done:timetable", chat)
        assert messages.onboarding_verify_fail_text("timetable") == q.edited_text
        with db() as s:
            seed_timetable(s)
        q = self._tap("onb:done:timetable", chat)
        assert "Step 2 of 4" in q.edited_text

        # Step 2 — attendance target: keep the default.
        q = self._tap("onb:target:keep", chat)
        assert "Step 3 of 4" in q.edited_text

        # Step 3 — daily goals (optional): Done refused, Skip advances.
        q = self._tap("onb:done:goals", chat)
        assert messages.onboarding_verify_fail_text("goals") == q.edited_text
        q = self._tap("onb:skip:goals", chat)
        assert "Step 4 of 4" in q.edited_text

        # Step 4 — exams & calendar (optional): same pattern.
        q = self._tap("onb:done:academic", chat)
        assert messages.onboarding_verify_fail_text("academic") == q.edited_text
        q = self._tap("onb:skip:academic", chat)
        assert messages.onboarding_done_text() in q.edited_text
        assert "/today" in q.edited_text  # the welcome rides along

        # Once finished, /start is the plain welcome.
        u = make_update(chat_id=chat)
        run(handlers.start(u, FakeContext()))
        assert u.effective_message.sent_text == messages.WELCOME_TEXT

    def test_start_resumes_incomplete_wizard(self, db):
        chat = 702
        with db() as s:
            seed_timetable(s)
        run(handlers.setup(make_update(chat_id=chat), FakeContext()))
        self._tap("onb:done:timetable", chat)  # land on targets, don't finish

        u = make_update(chat_id=chat)
        run(handlers.start(u, FakeContext()))
        assert "Step 2 of 4" in u.effective_message.sent_text

    def test_populated_db_start_is_welcome_without_wizard(self, db):
        # A DB that predates onboarding (data, but no wizard state) is treated
        # as set up — never forced through the wizard.
        chat = 703
        with db() as s:
            seed_timetable(s)
        u = make_update(chat_id=chat)
        run(handlers.start(u, FakeContext()))
        assert u.effective_message.sent_text == messages.WELCOME_TEXT

    def test_done_steps_auto_skip_when_data_exists(self, db):
        # Goals/calendar already present are satisfied: the wizard flies past
        # them and only asks about the target.
        chat = 704
        with db() as s:
            seed_timetable(s)
            s.add(DailyActivity(name="DSA", minutes_per_day=180))
            s.add(CalendarEvent(event_date=date(2026, 3, 1), title="Holiday", kind="HOLIDAY"))
            s.commit()
        run(handlers.setup(make_update(chat_id=chat), FakeContext()))
        q = self._tap("onb:target:keep", chat)
        assert messages.onboarding_done_text() in q.edited_text  # nothing left to ask

    def test_custom_target_text_capture(self, db):
        chat = 705
        with db() as s:
            seed_timetable(s)
        run(handlers.setup(make_update(chat_id=chat), FakeContext()))
        self._tap("onb:done:timetable", chat)
        q = self._tap("onb:target:custom", chat)
        assert q.edited_text == messages.onboarding_custom_target_prompt_text()

        u = make_update(text="85", chat_id=chat)
        run(handlers.handle_text(u, FakeContext()))
        assert "Step 3 of 4" in u.effective_message.sent_text  # wizard advanced
        with db() as s:
            assert s.query(Subject).first().target_attendance_percentage == 85.0

    def test_invalid_custom_target_keeps_capture_armed(self, db):
        chat = 706
        with db() as s:
            seed_timetable(s)
        run(handlers.setup(make_update(chat_id=chat), FakeContext()))
        self._tap("onb:done:timetable", chat)
        self._tap("onb:target:custom", chat)

        for bad in ("banana", "150", "0"):
            u = make_update(text=bad, chat_id=chat)
            run(handlers.handle_text(u, FakeContext()))
            assert u.effective_message.sent_text == messages.onboarding_custom_target_prompt_text()
        with db() as s:
            assert s.query(Subject).first().target_attendance_percentage == 75.0
        # /cancel disarms the capture.
        run(handlers.cancel(make_update(chat_id=chat), FakeContext()))


class TestAskAndWhy:
    def test_ask_usage(self, db):
        u = make_update()
        run(handlers.ask(u, FakeContext([])))
        assert "Usage:" in u.effective_message.sent_text
        assert "/ask <question>" in u.effective_message.sent_text

    def test_ask_answer(self, db, monkeypatch):
        async def fake_answer(question, world_state, history=None):
            return "fake answer"
        monkeypatch.setattr(handlers, "answer_question", fake_answer)
        u = make_update(["which", "subject"])
        run(handlers.ask(u, FakeContext(["which", "subject"])))
        assert u.effective_message.sent_text == "fake answer"

    def test_ask_answer_is_cleaned_of_markdown(self, db, monkeypatch):
        # The bot strips markdown the LLM leaks — the chat reads as plain
        # text with • bullets, never raw # / ** / backticks.
        async def fake_answer(question, world_state, history=None):
            return "## Head\n- **bold** item\n`code`"

        monkeypatch.setattr(handlers, "answer_question", fake_answer)
        u = make_update(["which", "subject"])
        run(handlers.ask(u, FakeContext(["which", "subject"])))
        assert u.effective_message.sent_text == "Head\n• bold item\ncode"

    def test_why_no_arg(self, db):
        u = make_update()
        run(handlers.why(u, FakeContext([])))
        assert "Usage: /ask why" in u.effective_message.sent_text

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
        assert "Usage: /goal add" in u.effective_message.sent_text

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

    def test_edit_list_sends_html_parse_mode_for_the_table(self, db):
        # The <pre> table only renders when the message is sent with HTML
        # parse mode — this wiring is the whole point of the feature.
        with db() as session:
            subj = seed_subject(session)
            session.add(
                TimetableSlot(subject_id=subj.id, day_of_week=DayOfWeek.MONDAY,
                              start_time=time(9, 0), end_time=time(9, 55))
            )
            session.commit()
        u = make_update()
        run(handlers.edit(u, FakeContext()))
        assert u.effective_message.sent_kwargs.get("parse_mode") == "HTML"
        assert u.effective_message.sent_text.startswith("<pre>")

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
        assert "/academic exam add" in u.effective_message.sent_text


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


class TestRecommend:
    def _add(self, text):
        run(handlers.idea(make_update(), FakeContext(text.split())))

    def test_recommend_passes_situation_and_suggestions(self, db, monkeypatch):
        captured = {}

        async def fake_recommend(situation, suggestions, **kwargs):
            captured["situation"] = situation
            captured["commands"] = [s.command for s in suggestions]
            return "phrased"

        monkeypatch.setattr(handlers, "recommend_agent", fake_recommend)
        self._add("learn SQL")
        u = make_update()
        run(handlers.recommend(u, FakeContext()))
        assert "/timetable scan" in captured["commands"]  # no timetable yet
        assert "/inspire" in captured["commands"]  # free + an open idea
        assert "IDEAS" in captured["situation"]
        assert u.effective_message.sent_text == "phrased"

    def test_recommend_template_without_key(self, db, monkeypatch):
        monkeypatch.setattr(settings, "GROQ_API_KEY", None)
        self._add("learn SQL")
        u = make_update()
        run(handlers.recommend(u, FakeContext()))
        text = u.effective_message.sent_text
        assert "🧭" in text
        assert "/timetable scan" in text and "/today" in text
        assert "/recommend re-asks" in text

    def test_recommend_empty_brain(self, db, monkeypatch):
        monkeypatch.setattr(settings, "GROQ_API_KEY", None)
        u = make_update()
        run(handlers.recommend(u, FakeContext()))
        assert "/today" in u.effective_message.sent_text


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


class TestIdeas:
    def _add(self, text, db=None):
        """Save an idea the real way: the /idea command (never auto-capture)."""
        u = make_update()
        run(handlers.idea(u, FakeContext(text.split())))
        return u

    def test_handle_text_does_not_auto_capture(self, db):
        u = make_update(text="random thought")
        run(handlers.handle_text(u, FakeContext()))
        assert u.effective_message.sent_text is None
        with db() as session:
            assert session.query(idea.Idea).count() == 0

    def test_handle_text_armed_edit_rewrites(self, db):
        self._add("old text")
        idea_flow.begin_edit(1, 1)
        u = make_update(text="new text")
        run(handlers.handle_text(u, FakeContext()))
        assert "updated" in u.effective_message.sent_text
        with db() as session:
            assert session.query(idea.Idea).first().content == "new text"

    def test_handle_photo_ignored_without_flow(self, db):
        # chat_id=2 keeps this independent of any photo flow armed for chat 1
        # by earlier tests (idea_flow state is module-level, like scan_flow).
        u = make_update(
            photo=[SimpleNamespace(file_id="FILE-1")], caption="whiteboard plan", chat_id=2
        )
        run(handlers.handle_photo(u, FakeContext()))
        assert u.effective_message.sent_text is None
        with db() as session:
            assert session.query(idea.Idea).count() == 0

    def test_idea_photo_with_extra_args_is_text(self, db):
        # 'photo' only arms the capture flow when it's the whole command —
        # '/idea photo idea' must save a normal text idea.
        u = make_update()
        run(handlers.idea(u, FakeContext(["photo", "idea", "about", "x"])))
        assert "Noted — idea #1" in u.effective_message.sent_text
        with db() as session:
            row = session.query(idea.Idea).first()
            assert row.content == "photo idea about x"
        assert idea_flow.awaiting_photo(1) is False

    def test_idea_photo_flow_saves(self, db):
        u0 = make_update()
        run(handlers.idea(u0, FakeContext(["photo"])))
        assert "Send me the photo" in u0.effective_message.sent_text
        u = make_update(photo=[SimpleNamespace(file_id="FILE-1")], caption="whiteboard plan")
        run(handlers.handle_photo(u, FakeContext()))
        assert "Noted — idea #1" in u.effective_message.sent_text
        with db() as session:
            row = session.query(idea.Idea).first()
            assert row.photo_file_id == "FILE-1"
            assert row.content == "whiteboard plan"

    def test_idea_command_add_view_done_del(self, db):
        u0 = make_update()
        run(handlers.idea(u0, FakeContext(["Build", "a", "bot"])))
        assert "Noted — idea #1" in u0.effective_message.sent_text
        u = make_update()
        run(handlers.idea(u, FakeContext(["1"])))
        assert "Build a bot" in u.effective_message.sent_text
        u2 = make_update()
        run(handlers.idea(u2, FakeContext(["done", "1"])))
        assert "marked done" in u2.effective_message.sent_text
        u3 = make_update()
        run(handlers.idea(u3, FakeContext(["del", "1"])))
        assert "deleted" in u3.effective_message.sent_text

    def test_idea_command_usage_and_unknown(self, db):
        u = make_update()
        run(handlers.idea(u, FakeContext([])))
        assert "Usage:" in u.effective_message.sent_text
        u2 = make_update()
        run(handlers.idea(u2, FakeContext(["99"])))
        assert "No idea #99" in u2.effective_message.sent_text

    def test_ideas_list(self, db):
        self._add("first idea")
        self._add("second idea")
        u = make_update()
        run(handlers.ideas(u, FakeContext()))
        assert "2 open" in u.effective_message.sent_text
        assert "#1 first idea" in u.effective_message.sent_text
        assert "#2 second idea" in u.effective_message.sent_text

    def test_ideas_list_empty(self, db):
        u = make_update()
        run(handlers.ideas(u, FakeContext()))
        assert "No ideas yet" in u.effective_message.sent_text

    def test_tags_auto_extracted_and_listed(self, db):
        self._add("pomodoro bot #project")
        self._add("learn SQL #study")
        u = make_update()
        run(handlers.ideas(u, FakeContext()))
        assert "#project" in u.effective_message.sent_text
        assert "#study" in u.effective_message.sent_text

    def test_ideas_filter_by_tag(self, db):
        self._add("pomodoro bot #project")
        self._add("learn SQL #study")
        u = make_update()
        run(handlers.ideas(u, FakeContext(["#study"])))
        assert "learn SQL" in u.effective_message.sent_text
        assert "pomodoro" not in u.effective_message.sent_text

    def test_ideas_filter_empty_tag(self, db):
        u = make_update()
        run(handlers.ideas(u, FakeContext(["#missing"])))
        assert "No ideas tagged #missing" in u.effective_message.sent_text

    def test_idea_tag_command(self, db):
        self._add("whiteboard photo idea")
        u = make_update()
        run(handlers.idea(u, FakeContext(["tag", "1", "#project", "study"])))
        assert "tagged: #project #study" in u.effective_message.sent_text
        with db() as session:
            assert session.query(idea.Idea).first().tags == ["project", "study"]

    def test_idea_tag_clears(self, db):
        self._add("auto #project")
        u = make_update()
        run(handlers.idea(u, FakeContext(["tag", "1"])))
        assert "cleared" in u.effective_message.sent_text

    def test_inspire_tag_routes_to_agent(self, db, monkeypatch):
        captured = {}

        async def fake_inspire(rows, topic=None, tag=None, **kwargs):
            captured["rows"] = rows
            captured["tag"] = tag
            return "chunked"

        monkeypatch.setattr(handlers, "inspire_ideas", fake_inspire)
        self._add("bot idea #project")
        self._add("study plan #study")
        u = make_update()
        run(handlers.inspire(u, FakeContext(["#project"])))
        assert captured["tag"] == "project"
        assert [i.content for i in captured["rows"]] == ["bot idea #project"]
        assert u.effective_message.sent_text == "chunked"

    def test_inspire_tag_with_no_matches(self, db):
        u = make_update()
        run(handlers.inspire(u, FakeContext(["#missing"])))
        assert "No ideas tagged #missing" in u.effective_message.sent_text

    def test_docs_empty(self, db):
        u = make_update()
        run(handlers.docs(u, FakeContext()))
        assert "No ideas yet" in u.effective_message.sent_text

    def test_vault_empty(self, db):
        u = make_update()
        run(handlers.vault(u, FakeContext()))
        assert "No ideas yet" in u.effective_message.sent_text

    def test_vault_sends_obsidian_zip(self, db):
        import io
        import zipfile

        self._add("build a bot #project")
        run(handlers.idea(make_update(), FakeContext(["folder", "1", "projects"])))
        u = make_update()
        run(handlers.vault(u, FakeContext()))
        doc = u.effective_message.sent_document
        assert doc is not None
        assert doc.filename == "brain_vault.zip"
        with zipfile.ZipFile(io.BytesIO(doc.input_file_content)) as zf:
            names = zf.namelist()
            assert "README.md" in names
            # The #project hashtag stays in the note title/slug.
            assert "projects/1-build-a-bot-project.md" in names
            assert "status: open" in zf.read("projects/1-build-a-bot-project.md").decode()

    def test_docs_sends_markdown_document(self, db):
        self._add("build a bot #project")
        u = make_update()
        run(handlers.docs(u, FakeContext()))
        doc = u.effective_message.sent_document
        assert doc is not None
        assert doc.filename == "brain_plan.md"
        text = doc.input_file_content.decode("utf-8")
        assert "# 🧠 Lumina Brain" in text
        assert "build a bot" in text
        assert "**Open:** 1 · **Done:** 0" in text

    def test_inspire_tag_with_extra_words_is_ambiguous(self, db):
        u = make_update()
        run(handlers.inspire(u, FakeContext(["#project", "extra"])))
        assert "Usage:" in u.effective_message.sent_text

    def test_ideas_with_extra_args_shows_usage(self, db):
        u = make_update()
        run(handlers.ideas(u, FakeContext(["#a", "b"])))
        assert "Usage:" in u.effective_message.sent_text

    def test_ideas_tree_when_folders_exist(self, db):
        self._add("inbox thought")  # idea 1 stays in the Inbox
        self._add("filed thought")  # idea 2 gets filed
        run(handlers.idea(make_update(), FakeContext(["folder", "2", "projects/app-ideas"])))
        u2 = make_update()
        run(handlers.ideas(u2, FakeContext()))
        assert "folder tree" in u2.effective_message.sent_text
        assert "📁 Inbox · 1 open" in u2.effective_message.sent_text
        assert "projects · 1 open" in u2.effective_message.sent_text
        assert "app-ideas · 1 open" in u2.effective_message.sent_text

    def test_ideas_stays_flat_list_when_nothing_filed(self, db):
        # The tree is an empty Inbox until something is filed — showing the
        # flat list keeps a fresh brain low-friction.
        self._add("first idea")
        u = make_update()
        run(handlers.ideas(u, FakeContext()))
        assert "🧠 Brain · 1 open" in u.effective_message.sent_text
        assert "#1 first idea" in u.effective_message.sent_text
        assert "folder tree" not in u.effective_message.sent_text

    def test_ideas_opens_folder(self, db):
        self._add("pomodoro plan")
        run(handlers.idea(make_update(), FakeContext(["folder", "1", "projects"])))
        self._add("inbox thought")
        u = make_update()
        run(handlers.ideas(u, FakeContext(["projects"])))
        assert "🧠 Brain — projects" in u.effective_message.sent_text
        assert "pomodoro plan" in u.effective_message.sent_text
        assert "inbox thought" not in u.effective_message.sent_text

    def test_ideas_folder_with_spaces_in_name(self, db):
        self._add("revision plan")
        run(handlers.idea(make_update(), FakeContext(["folder", "1", "study", "notes"])))
        u = make_update()
        run(handlers.ideas(u, FakeContext(["study", "notes"])))
        assert "revision plan" in u.effective_message.sent_text

    def test_ideas_empty_folder_suggests_subfolders(self, db):
        self._add("nested")
        run(handlers.idea(make_update(), FakeContext(["folder", "1", "projects/app-ideas"])))
        u = make_update()
        run(handlers.ideas(u, FakeContext(["projects"])))
        assert "No ideas in 'projects'" in u.effective_message.sent_text
        assert "/idea tree projects/app-ideas" in u.effective_message.sent_text

    def test_ideas_inbox_opens_root_even_with_folders(self, db):
        # Once a folder exists, the tree replaces the flat list — 'inbox'
        # must still open the unfiled ideas (folder == "").
        self._add("root idea")
        self._add("filed away idea")
        run(handlers.idea(make_update(), FakeContext(["folder", "2", "projects"])))
        u = make_update()
        run(handlers.ideas(u, FakeContext(["inbox"])))
        assert "🧠 Brain — Inbox" in u.effective_message.sent_text
        assert "root idea" in u.effective_message.sent_text
        assert "filed away idea" not in u.effective_message.sent_text

    def test_ideas_inbox_empty(self, db):
        self._add("filed away idea")
        run(handlers.idea(make_update(), FakeContext(["folder", "1", "projects"])))
        u = make_update()
        run(handlers.ideas(u, FakeContext(["inbox"])))
        assert "No ideas in 'Inbox'" in u.effective_message.sent_text

    def test_idea_folder_command_moves(self, db):
        self._add("whiteboard idea")
        u = make_update()
        run(handlers.idea(u, FakeContext(["folder", "1", "Projects/App"])))
        assert "filed under projects/app" in u.effective_message.sent_text
        with db() as session:
            assert session.query(idea.Idea).first().folder == "projects/app"

    def test_idea_move_command_to_inbox(self, db):
        self._add("whiteboard idea")
        run(handlers.idea(make_update(), FakeContext(["folder", "1", "projects"])))
        u = make_update()
        run(handlers.idea(u, FakeContext(["move", "1"])))
        assert "moved back to Inbox" in u.effective_message.sent_text
        with db() as session:
            assert session.query(idea.Idea).first().folder == ""

    def test_idea_folder_missing_idea(self, db):
        u = make_update()
        run(handlers.idea(u, FakeContext(["folder", "99", "projects"])))
        assert "No idea #99" in u.effective_message.sent_text

    def test_idea_folder_missing_id_shows_usage(self, db):
        u = make_update()
        run(handlers.idea(u, FakeContext(["folder"])))
        assert "Usage:" in u.effective_message.sent_text

    def test_idea_view_shows_folder(self, db):
        self._add("filed thought")
        run(handlers.idea(make_update(), FakeContext(["folder", "1", "projects"])))
        u = make_update()
        run(handlers.idea(u, FakeContext(["1"])))
        assert "📁 projects" in u.effective_message.sent_text

    def test_inspire_template_without_key(self, db, monkeypatch):
        monkeypatch.setattr(settings, "GROQ_API_KEY", None)
        self._add("learn SQL")
        u = make_update()
        run(handlers.inspire(u, FakeContext()))
        assert "GROQ_API_KEY" in u.effective_message.sent_text
        assert "learn SQL" in u.effective_message.sent_text

    def test_inspire_usage_when_no_ideas_and_no_topic(self, db):
        u = make_update()
        run(handlers.inspire(u, FakeContext()))
        assert "/inspire <topic>" in u.effective_message.sent_text

    def test_status_shows_brain_line(self, db):
        self._add("an open idea")
        u = make_update()
        run(handlers.status(u, FakeContext()))
        assert "1 open idea" in u.effective_message.sent_text

    def test_idea_callback_view(self, db):
        self._add("hello brain")
        u = make_update(data="idea:view:1")
        run(handlers.handle_callback(u, FakeContext()))
        assert "hello brain" in u.callback_query.message.sent_text

    def test_idea_callback_view_photo_idea(self, db):
        run(handlers.idea(make_update(), FakeContext(["photo"])))
        u = make_update(photo=[SimpleNamespace(file_id="FILE-9")], caption="whiteboard sketch")
        run(handlers.handle_photo(u, FakeContext()))
        u2 = make_update(data="idea:view:1")
        run(handlers.handle_callback(u2, FakeContext()))
        assert u2.callback_query.message.sent_photo_id == "FILE-9"
        assert "whiteboard sketch" in u2.callback_query.message.sent_caption

    def test_idea_callback_done(self, db):
        self._add("hello brain")
        u = make_update(data="idea:done:1")
        run(handlers.handle_callback(u, FakeContext()))
        assert "marked done" in u.callback_query.edited_text

    def test_idea_callback_delete_confirm_then_yes(self, db):
        self._add("hello brain")
        u = make_update(data="idea:del:1")
        run(handlers.handle_callback(u, FakeContext()))
        assert "Delete idea #1?" in u.callback_query.edited_text
        u2 = make_update(data="idea:delyes:1")
        run(handlers.handle_callback(u2, FakeContext()))
        assert "deleted" in u2.callback_query.edited_text
        with db() as session:
            assert session.query(idea.Idea).count() == 0

    def test_idea_callback_keep(self, db):
        self._add("hello brain")
        u = make_update(data="idea:delnope:1")
        run(handlers.handle_callback(u, FakeContext()))
        assert "Kept" in u.callback_query.edited_text

    def test_idea_callback_edit_arms_then_text_applies(self, db):
        self._add("old content")
        u = make_update(data="idea:edit:1")
        run(handlers.handle_callback(u, FakeContext()))
        assert "Send me the new text" in u.callback_query.edited_text
        u2 = make_update(text="fresh content")
        run(handlers.handle_text(u2, FakeContext()))
        assert "updated" in u2.effective_message.sent_text
        with db() as session:
            assert session.query(idea.Idea).first().content == "fresh content"

    def test_idea_callback_missing(self, db):
        u = make_update(data="idea:view:99")
        run(handlers.handle_callback(u, FakeContext()))
        assert "No idea #99" in u.callback_query.edited_text


class TestUmbrellaCommands:
    """The 11-command surface: /today, /goal, /timetable, /academic and the
    /idea tree|docs|vault + /ask why modes. Each umbrella delegates to the
    same handlers the old flat commands used — identical behavior, fewer
    words to remember."""

    def test_today_default_is_day_status(self, db):
        u = make_update()
        run(handlers.today(u, FakeContext()))
        assert "now" in u.effective_message.sent_text.lower()
        assert "/recommend" in u.effective_message.sent_text

    def test_today_report(self, db):
        with db() as session:
            seed_subject(session, present=3, absent=1)
        u = make_update(["report"])
        run(handlers.today(u, FakeContext(["report"])))
        assert "Attendance report" in u.effective_message.sent_text

    def test_today_week_is_digest(self, db):
        u = make_update(["week"])
        run(handlers.today(u, FakeContext(["week"])))
        assert "Weekly digest" in u.effective_message.sent_text

    def test_today_export(self, db):
        with db() as session:
            seed_subject(session, present=3, absent=1)
        u = make_update(["export"])
        run(handlers.today(u, FakeContext(["export"])))
        assert u.effective_message.sent_document is not None
        assert u.effective_message.sent_document.filename == "lumina_attendance.csv"

    def test_today_unknown_mode_shows_usage(self, db):
        u = make_update(["bogus"])
        run(handlers.today(u, FakeContext(["bogus"])))
        assert "/today report" in u.effective_message.sent_text

    def test_goal_list(self, db):
        run(handlers.add_activity(make_update(["DSA", "4h"]), FakeContext(["DSA", "4h"])))
        u = make_update()
        run(handlers.goal(u, FakeContext()))
        assert "DSA" in u.effective_message.sent_text

    def test_goal_add(self, db):
        u = make_update(["add", "DSA", "4h"])
        run(handlers.goal(u, FakeContext(["add", "DSA", "4h"])))
        assert "Added: DSA" in u.effective_message.sent_text

    def test_goal_add_bare_spec(self, db):
        # /goal DSA 4h means "add" — one less word to remember.
        u = make_update(["DSA", "4h"])
        run(handlers.goal(u, FakeContext(["DSA", "4h"])))
        assert "Added: DSA" in u.effective_message.sent_text

    def test_goal_remove(self, db):
        run(handlers.add_activity(make_update(["DSA", "4h"]), FakeContext(["DSA", "4h"])))
        u = make_update(["remove", "DSA"])
        run(handlers.goal(u, FakeContext(["remove", "DSA"])))
        assert "removed" in u.effective_message.sent_text.lower()

    def test_goal_remove_usage_when_no_name(self, db):
        u = make_update(["remove"])
        run(handlers.goal(u, FakeContext(["remove"])))
        assert "Usage: /goal remove" in u.effective_message.sent_text

    def test_goal_usage_via_add_without_args(self, db):
        u = make_update(["add"])
        run(handlers.goal(u, FakeContext(["add"])))
        assert "Usage: /goal add" in u.effective_message.sent_text

    def test_timetable_list(self, db):
        u = make_update()
        run(handlers.timetable(u, FakeContext()))
        assert "No timetable slots yet" in u.effective_message.sent_text

    def test_timetable_edit(self, db):
        with db() as session:
            seed_subject(session)
        u = make_update(["edit", "mon", "09:00-09:55", "DBMS"])
        run(handlers.timetable(u, FakeContext(["edit", "mon", "09:00-09:55", "DBMS"])))
        assert "set" in u.effective_message.sent_text.lower()

    def test_timetable_del(self, db):
        with db() as session:
            subj = seed_subject(session)
            session.add(
                TimetableSlot(subject_id=subj.id, day_of_week=DayOfWeek.MONDAY,
                              start_time=time(9, 0), end_time=time(9, 55))
            )
            session.commit()
        u = make_update(["del", "mon", "09:00"])
        run(handlers.timetable(u, FakeContext(["del", "mon", "09:00"])))
        assert "Removed" in u.effective_message.sent_text

    def test_timetable_clear(self, db):
        with db() as session:
            subj = seed_subject(session)
            session.add(
                TimetableSlot(subject_id=subj.id, day_of_week=DayOfWeek.MONDAY,
                              start_time=time(9, 0), end_time=time(9, 55))
            )
            session.commit()
        u = make_update(["clear"])
        run(handlers.timetable(u, FakeContext(["clear"])))
        assert "Cleared" in u.effective_message.sent_text

    def test_timetable_scan_begins_flow(self, db):
        u = make_update(["scan"])
        run(handlers.timetable(u, FakeContext(["scan"])))
        assert "Send me a photo" in u.effective_message.sent_text

    def test_academic_overview(self, db):
        u = make_update()
        run(handlers.academic(u, FakeContext()))
        text = u.effective_message.sent_text
        assert "Academic — everything in one place" in text
        assert "No exams" in text
        assert "No upcoming events" in text

    def test_academic_exam_add(self, db):
        with db() as session:
            seed_subject(session)
        u = make_update(["exam", "add", "DBMS", "2026-11-10"])
        run(handlers.academic(u, FakeContext(["exam", "add", "DBMS", "2026-11-10"])))
        assert "Added" in u.effective_message.sent_text

    def test_academic_calendar_add(self, db):
        u = make_update(["calendar", "add", "2026-08-15", "Holiday"])
        run(handlers.academic(u, FakeContext(["calendar", "add", "2026-08-15", "Holiday"])))
        assert "Holiday" in u.effective_message.sent_text

    def test_academic_syllabus_set(self, db):
        with db() as session:
            seed_subject(session)
        u = make_update(["syllabus", "DBMS", "18/25"])
        run(handlers.academic(u, FakeContext(["syllabus", "DBMS", "18/25"])))
        assert "72%" in u.effective_message.sent_text

    def test_academic_unknown_mode_shows_usage(self, db):
        u = make_update(["bogus"])
        run(handlers.academic(u, FakeContext(["bogus"])))
        assert "/academic exam" in u.effective_message.sent_text

    def test_academic_overview_sends_html_parse_mode_for_the_table(self, db):
        # The syllabus section is a <pre> table — the overview must be sent
        # with HTML parse mode for it to render.
        with db() as session:
            subj = Subject(name="DBMS", code="DBMS301")
            session.add(subj)
            session.flush()  # subject_id FK needs the id before the coverage row
            session.add(SubjectCoverage(subject_id=subj.id, covered_topics=18, total_topics=25))
            session.commit()
        u = make_update()
        run(handlers.academic(u, FakeContext()))
        assert u.effective_message.sent_kwargs.get("parse_mode") == "HTML"
        assert "<pre>" in u.effective_message.sent_text
        assert "🟡" in u.effective_message.sent_text  # 18/25 = ON_TRACK dot

    def test_academic_syllabus_list_sends_html_parse_mode(self, db):
        u = make_update(["syllabus"])
        run(handlers.academic(u, FakeContext(["syllabus"])))
        assert u.effective_message.sent_kwargs.get("parse_mode") == "HTML"
        assert "No syllabus coverage set" in u.effective_message.sent_text

    def test_idea_tree_is_the_explorer(self, db):
        run(handlers.idea(make_update(), FakeContext(["hello"])))
        u = make_update()
        run(handlers.idea(u, FakeContext(["tree"])))
        assert "🧠 Brain · 1 open" in u.effective_message.sent_text

    def test_idea_tree_opens_folder(self, db):
        run(handlers.idea(make_update(), FakeContext(["pomodoro plan"])))
        run(handlers.idea(make_update(), FakeContext(["folder", "1", "projects"])))
        u = make_update()
        run(handlers.idea(u, FakeContext(["tree", "projects"])))
        assert "🧠 Brain — projects" in u.effective_message.sent_text

    def test_idea_tree_tag_filter(self, db):
        run(handlers.idea(make_update(), FakeContext(["learn SQL #study"])))
        u = make_update()
        run(handlers.idea(u, FakeContext(["tree", "#study"])))
        assert "learn SQL" in u.effective_message.sent_text

    def test_idea_docs_mode(self, db):
        run(handlers.idea(make_update(), FakeContext(["build a bot"])))
        u = make_update()
        run(handlers.idea(u, FakeContext(["docs"])))
        doc = u.effective_message.sent_document
        assert doc is not None and doc.filename == "brain_plan.md"

    def test_idea_vault_mode(self, db):
        run(handlers.idea(make_update(), FakeContext(["build a bot"])))
        u = make_update()
        run(handlers.idea(u, FakeContext(["vault"])))
        doc = u.effective_message.sent_document
        assert doc is not None and doc.filename == "brain_vault.zip"

    def test_idea_docs_and_vault_empty(self, db):
        u = make_update()
        run(handlers.idea(u, FakeContext(["docs"])))
        assert "No ideas yet" in u.effective_message.sent_text
        u2 = make_update()
        run(handlers.idea(u2, FakeContext(["vault"])))
        assert "No ideas yet" in u2.effective_message.sent_text

    def test_ask_why_routes_to_explainer(self, db, monkeypatch):
        async def fake_explain(*args, **kwargs):
            return "explainer answer"

        monkeypatch.setattr(handlers, "explain_attendance", fake_explain)
        with db() as session:
            seed_subject(session, present=3, absent=1)
        u = make_update(["why", "DBMS"])
        run(handlers.ask(u, FakeContext(["why", "DBMS"])))
        assert u.effective_message.sent_text == "explainer answer"

    def test_ask_why_without_subject_falls_to_qa(self, db, monkeypatch):
        async def fake_answer(question, world_state, history=None):
            return f"answered: {question}"

        monkeypatch.setattr(handlers, "answer_question", fake_answer)
        u = make_update(["why", "is", "my", "attendance", "low"])
        run(handlers.ask(u, FakeContext(["why", "is", "my", "attendance", "low"])))
        assert u.effective_message.sent_text == "answered: why is my attendance low"


class TestGapPlanFlow:
    """Slice M — the 'one rule': the user's reply to a gap ask becomes their
    plan, and it's quoted back in the mid-gap reminder."""

    def test_text_captures_plan_when_ask_armed(self, db, monkeypatch):
        from models.bot import GapPlan

        monkeypatch.setattr(handlers, "local_now", lambda: datetime(2026, 8, 3, 10, 30))
        gap_plan_flow.begin(1, date(2026, 8, 3), time(10, 0), time(11, 0))
        u = make_update(text="1 DSA problem and revise sorting")
        run(handlers.handle_text(u, FakeContext()))
        assert "Got it" in u.effective_message.sent_text
        with db() as session:
            plan = session.query(GapPlan).first()
            assert plan.plan_text == "1 DSA problem and revise sorting"
            assert plan.day == date(2026, 8, 3)
            assert plan.gap_start == time(10, 0)

    def test_stale_gap_reply_not_stored(self, db, monkeypatch):
        from models.bot import GapPlan

        monkeypatch.setattr(handlers, "local_now", lambda: datetime(2026, 8, 3, 10, 30))
        gap_plan_flow.begin(1, date(2026, 8, 3), time(8, 0), time(9, 0))  # already ended
        u = make_update(text="too late")
        run(handlers.handle_text(u, FakeContext()))
        assert "already ended" in u.effective_message.sent_text
        with db() as session:
            assert session.query(GapPlan).count() == 0

    def test_later_ask_overwrites_pending_and_captures(self, db, monkeypatch):
        # The user ignores gap 1's ask; gap 2's ask overwrites the pending
        # flow. Their reply becomes gap 2's plan (the message they're
        # actually answering) — never gap 1's.
        from models.bot import GapPlan

        monkeypatch.setattr(handlers, "local_now", lambda: datetime(2026, 8, 3, 11, 5))
        gap_plan_flow.begin(1, date(2026, 8, 3), time(10, 0), time(11, 0))  # gap 1 (ignored)
        gap_plan_flow.begin(1, date(2026, 8, 3), time(11, 0), time(12, 0))  # gap 2
        u = make_update(text="revise notes")
        run(handlers.handle_text(u, FakeContext()))
        assert "Got it" in u.effective_message.sent_text
        with db() as session:
            plan = session.query(GapPlan).first()
            assert plan.gap_start == time(11, 0)
            assert plan.plan_text == "revise notes"

    def test_text_ignored_without_armed_flow(self, db):
        u = make_update(text="just a thought")
        run(handlers.handle_text(u, FakeContext()))
        assert u.effective_message.sent_text is None

    def test_gapask_skip_callback(self, db):
        u = make_update(data="gapask:2026-08-03:10:00:SKIP")
        run(handlers.handle_callback(u, FakeContext()))
        assert u.callback_query.answered
        assert "skipping" in u.callback_query.edited_text

    def test_cancel_clears_pending_ask(self, db):
        gap_plan_flow.begin(1, date(2026, 8, 3), time(10, 0), time(11, 0))
        u = make_update()
        run(handlers.cancel(u, FakeContext()))
        assert gap_plan_flow.awaiting(1) is False
