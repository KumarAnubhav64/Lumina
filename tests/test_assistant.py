import asyncio
from datetime import date, datetime, time, timedelta
from types import SimpleNamespace

import pytest

from agents import assistant
from logic.attendance import AttendanceSnapshot, RiskTier
from logic.gaps import Gap
from models.academic import AttendanceLog, AttendanceStatus, DayOfWeek, Subject, TimetableSlot
from models.bot import ConversationMessage
from services.assistant_service import (
    KEEP_PER_CHAT,
    add_message,
    build_world_state,
    recent_messages,
)
from services.attendance_service import SubjectRisk
from services.timetable_service import TimetableEntry

MONDAY = date(2026, 8, 3)
CHAT = 6390328905


def snap(percentage, tier, present, total, bunk=0, recover=0, cliff=0):
    return AttendanceSnapshot(
        present=present,
        total=total,
        target=75.0,
        percentage=percentage,
        tier=tier,
        bunk_allowance=bunk,
        recovery_classes=recover,
        recovery_if_skip_next=cliff,
    )


def add_subject(db, code="DBMS301", name="DBMS"):
    subject = Subject(name=name, code=code, professor_name="Prof", target_attendance_percentage=75.0)
    db.add(subject)
    db.flush()
    return subject


def add_slot(db, subject, day, start, end):
    db.add(
        TimetableSlot(
            subject_id=subject.id,
            day_of_week=day,
            start_time=start,
            end_time=end,
            room_number="R-101",
            is_lab=False,
        )
    )
    db.flush()


def add_logs(db, subject, present, absent):
    for i in range(present):
        db.add(
            AttendanceLog(
                subject_id=subject.id,
                date=MONDAY - timedelta(days=i),
                status=AttendanceStatus.PRESENT,
            )
        )
    for i in range(absent):
        db.add(
            AttendanceLog(
                subject_id=subject.id,
                date=MONDAY - timedelta(days=present + i),
                status=AttendanceStatus.ABSENT,
            )
        )
    db.flush()


def _seeded(db):
    subject = add_subject(db)
    add_slot(db, subject, DayOfWeek.MONDAY, time(9, 0), time(10, 0))
    add_slot(db, subject, DayOfWeek.MONDAY, time(11, 0), time(12, 0))
    add_logs(db, subject, present=3, absent=1)  # 75% -> WARNING, bunk 0
    return subject


class FakeLLM:
    def __init__(self, text="Attend DBMS — you're at the line."):
        self.text = text
        self.captured = None

    async def ainvoke(self, messages):
        self.captured = messages
        return SimpleNamespace(content=self.text)


class RaisingLLM:
    async def ainvoke(self, messages):
        raise RuntimeError("rate limited")


class TestRenderWorldState:
    def test_includes_computed_facts(self):
        subjects = [SubjectRisk("DBMS301", "DBMS", snap(75.0, RiskTier.WARNING, 30, 40, bunk=0, cliff=3))]
        entries = [TimetableEntry(time(9, 0), time(10, 0), "DBMS", "R-101")]
        gaps = [Gap(time(10, 0), time(11, 0), 60)]
        world = assistant.render_world_state(
            today=MONDAY,
            now=time(10, 30),
            subjects=subjects,
            entries=entries,
            gaps=gaps,
            in_class=None,
            current_gap=gaps[0],
            upcoming=None,
            week="MONDAY: 09:00-10:00 DBMS",
        )
        assert "TODAY: Monday" in world
        assert "DBMS (DBMS301): 75.0% (30/40) WARNING" in world
        assert "skip next → need 3 straight" in world
        assert "09:00-10:00 DBMS @ R-101" in world
        assert "FREE GAPS TODAY: 10:00-11:00 (60 min)" in world
        assert "Free for 60 min until" in world
        assert "THIS WEEK:" in world and "MONDAY: 09:00-10:00 DBMS" in world

    def test_no_data_case(self):
        world = assistant.render_world_state(
            today=MONDAY, now=time(9, 0), subjects=[], entries=[], gaps=[],
            in_class=None, current_gap=None, upcoming=None, week="MONDAY: no classes",
        )
        assert "no attendance data yet" in world
        assert "TODAY'S CLASSES: none." in world
        assert "No classes today." in world

    def test_in_class_described(self):
        entries = [TimetableEntry(time(9, 0), time(10, 0), "DBMS", None)]
        world = assistant.render_world_state(
            today=MONDAY, now=time(9, 30), subjects=[], entries=entries, gaps=[],
            in_class=entries[0], current_gap=None, upcoming=None, week="",
        )
        assert "In class (DBMS) until 10:00" in world


class TestAnswerQuestion:
    def test_uses_llm_response_and_read_only_prompt(self):
        llm = FakeLLM("You can safely skip DBMS.")
        out = asyncio.run(
            assistant.answer_question("Can I skip DBMS?", "WORLD", [("human", "hi")], llm=llm)
        )
        assert out == "You can safely skip DBMS."
        assert "read-only" in llm.captured[0][1]
        assert ("human", "hi") in llm.captured
        # World state is its own message; the question is isolated (injection hardening).
        assert llm.captured[-2] == ("system", "WORLD STATE:\nWORLD")
        assert llm.captured[-1] == ("human", "Can I skip DBMS?")

    def test_falls_back_without_key(self, monkeypatch):
        monkeypatch.setattr(assistant.settings, "GROQ_API_KEY", None)
        out = asyncio.run(assistant.answer_question("How am I doing?", "WORLD"))
        assert "Read-only digest" in out
        assert "WORLD" in out

    def test_falls_back_on_llm_error(self):
        out = asyncio.run(
            assistant.answer_question("How am I doing?", "WORLD", llm=RaisingLLM())
        )
        assert "Read-only digest" in out


class TestTemplateAnswer:
    def test_digest(self):
        text = assistant.template_answer("question", "WORLD STATE\nfoo")
        assert "Read-only digest" in text and "WORLD STATE\nfoo" in text


class TestConversationMemory:
    def test_roundtrip_order_and_limit(self, db):
        add_message(db, CHAT, "human", "q1")
        add_message(db, CHAT, "assistant", "a1")
        add_message(db, CHAT, "human", "q2")
        messages = recent_messages(db, CHAT)
        assert messages == [("human", "q1"), ("assistant", "a1"), ("human", "q2")]

    def test_chat_isolation(self, db):
        add_message(db, CHAT, "human", "mine")
        add_message(db, 999, "human", "other")
        assert recent_messages(db, CHAT) == [("human", "mine")]

    def test_limit_oldest_first(self, db):
        for i in range(5):
            add_message(db, CHAT, "human", f"q{i}")
        assert recent_messages(db, CHAT, limit=3) == [("human", "q2"), ("human", "q3"), ("human", "q4")]

    def test_prunes_old_rows_per_chat(self, db):
        for i in range(KEEP_PER_CHAT + 5):
            add_message(db, CHAT, "human", f"q{i}")
        assert db.query(ConversationMessage).count() == KEEP_PER_CHAT
        oldest = db.query(ConversationMessage).order_by(ConversationMessage.id).first()
        assert oldest.content == f"q{5}"  # q0..q4 pruned, q5 is the oldest survivor


class TestBuildWorldState:
    def test_full_world_state_from_db(self, db):
        _seeded(db)
        world = build_world_state(db, time(10, 30), today=MONDAY)
        assert "TODAY: Monday" in world
        assert "DBMS (DBMS301): 75.0% (3/4)" in world  # 3 present + 1 absent
        assert "WARNING" in world
        assert "09:00-10:00 DBMS" in world and "11:00-12:00 DBMS" in world
        assert "FREE GAPS TODAY: 10:00-11:00 (60 min)" in world
        assert "MONDAY: 09:00-10:00 DBMS @ R-101 | 11:00-12:00 DBMS @ R-101" in world
