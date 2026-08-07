"""Tests for the guarded send wrapper and the completion dedupe contract.

The core invariant: `completion` (the mark_*_sent dedupe) runs only on
confirmed success — never on enqueue — and the drainer runs it after a
successful re-send. So no double-nudges and no lost marks.
"""

import asyncio

from telegram.error import Forbidden, NetworkError

from bot import send as send_mod
from bot.send import run_completion, send_guarded
from models.bot import InteractionLog
from services.redis_backend import MemoryRedis
from services.retry_queue import RETRY_QUEUE_KEY, drain_due, enqueue

FIXED_NOW = 1_754_000_000.0

COMPLETION = {
    "type": "attendance_prompt",
    "subject_code": "CS301",
    "subject_name": "DBMS",
    "start": "09:00",
    "end": "10:00",
    "day": "2026-08-03",
}


def run(coro):
    return asyncio.run(coro)


class _Bot:
    def __init__(self, exc=None):
        self.exc = exc
        self.calls = []

    async def send_message(self, **kwargs):
        self.calls.append(kwargs)
        if self.exc is not None:
            raise self.exc


class _Context:
    def __init__(self, bot):
        self.bot = bot


class _CompletionRecorder:
    def __init__(self):
        self.calls = []

    async def __call__(self, completion):
        self.calls.append(completion)


class TestSendGuarded:
    def test_success_runs_completion_and_queues_nothing(self, monkeypatch):
        bot = _Bot()
        recorder = _CompletionRecorder()
        monkeypatch.setattr(send_mod, "run_completion", recorder)
        redis = MemoryRedis(now=lambda: FIXED_NOW)
        monkeypatch.setattr("services.retry_queue.get_redis", lambda: redis)

        result = run(
            send_guarded(
                _Context(bot),
                123,
                text="nudge",
                reply_markup=None,
                parse_mode="HTML",
                completion=COMPLETION,
            )
        )
        assert result == "sent"
        assert bot.calls == [
            {
                "chat_id": 123,
                "text": "nudge",
                "reply_markup": None,
                "parse_mode": "HTML",
            }
        ]
        assert recorder.calls == [COMPLETION]
        assert redis.zcard(RETRY_QUEUE_KEY) == 0

    def test_transient_error_enqueues_without_completion(self, monkeypatch):
        bot = _Bot(exc=NetworkError("blip"))
        recorder = _CompletionRecorder()
        monkeypatch.setattr(send_mod, "run_completion", recorder)
        redis = MemoryRedis(now=lambda: FIXED_NOW)
        monkeypatch.setattr("services.retry_queue.get_redis", lambda: redis)

        result = run(send_guarded(_Context(bot), 123, text="nudge", completion=COMPLETION))
        assert result == "queued"
        assert recorder.calls == []  # dedupe mark must NOT run on failure
        assert redis.zcard(RETRY_QUEUE_KEY) == 1

    def test_forbidden_is_dropped_and_logged(self, monkeypatch, capsys):
        bot = _Bot(exc=Forbidden("blocked"))
        recorder = _CompletionRecorder()
        monkeypatch.setattr(send_mod, "run_completion", recorder)
        redis = MemoryRedis(now=lambda: FIXED_NOW)
        monkeypatch.setattr("services.retry_queue.get_redis", lambda: redis)

        result = run(send_guarded(_Context(bot), 123, text="nudge", completion=COMPLETION))
        assert result == "dropped"
        assert recorder.calls == []
        assert redis.zcard(RETRY_QUEUE_KEY) == 0
        assert "dropped" in capsys.readouterr().out


class TestRunCompletion:
    def test_attendance_prompt_marks_exactly_once(self, db):
        run(run_completion(COMPLETION, db_factory=lambda: db))
        rows = db.query(InteractionLog).filter_by(event_type="attendance_prompt").all()
        assert len(rows) == 1
        assert rows[0].key == "2026-08-03|CS301|10:00"

    def test_unknown_type_is_noop(self, db):
        run(run_completion({"type": "not_a_real_type"}, db_factory=lambda: db))
        assert db.query(InteractionLog).count() == 0

    def test_gap_plan_ask_arms_flow_and_marks(self, db):
        from bot import gap_plan_flow

        payload = {
            "type": "gap_plan_ask",
            "chat_id": 7,
            "day": "2026-08-03",
            "start": "10:00",
            "end": "11:00",
            "duration_minutes": 60,
            "following_subject": "DSA",
            "hint": None,
        }
        run(run_completion(payload, db_factory=lambda: db))
        assert gap_plan_flow.awaiting(7) is True
        assert db.query(InteractionLog).filter_by(event_type="gap_plan_ask").count() == 1
        gap_plan_flow.cancel(7)


class TestDrainerEndToEnd:
    def test_failing_nudge_resends_and_marks_exactly_once(self, db):
        """The full fail-safe: a nudge that fails once is re-sent by the
        drainer and its dedupe mark runs exactly once (no double-nudges)."""
        redis = MemoryRedis(now=lambda: FIXED_NOW)
        run(
            enqueue(
                redis=redis, chat_id=123, text="nudge", completion=COMPLETION, now=FIXED_NOW
            )
        )

        calls = []

        class _FlakyBot:
            def __init__(self):
                self.failed = False

            async def send_message(self, **kwargs):
                calls.append(kwargs)
                if not self.failed:
                    self.failed = True
                    raise NetworkError("first attempt fails")

        bot = _FlakyBot()

        async def send(chat_id, text, *, parse_mode=None, reply_markup=None):
            await bot.send_message(
                chat_id=chat_id, text=text, parse_mode=parse_mode, reply_markup=reply_markup
            )

        async def complete(payload):
            await run_completion(payload, db_factory=lambda: db)

        # First drain (envelope due at now+30s): fails, re-queued with
        # attempt=2, due at now+30+60 = +90.
        sent = run(drain_due(redis, send=send, complete=complete, now=FIXED_NOW + 30))
        assert sent == 0
        assert redis.zcard(RETRY_QUEUE_KEY) == 1

        # Second drain (60s later): succeeds, completion runs once.
        sent = run(drain_due(redis, send=send, complete=complete, now=FIXED_NOW + 90))
        assert sent == 1
        assert redis.zcard(RETRY_QUEUE_KEY) == 0
        assert len(calls) == 2  # attempted twice total

        rows = db.query(InteractionLog).filter_by(event_type="attendance_prompt").all()
        assert len(rows) == 1  # dedupe mark ran exactly once
