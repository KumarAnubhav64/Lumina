"""Unit tests for the durable retry queue (Slice O).

Pure logic over MemoryRedis — zero network. Async surfaces are exercised
with asyncio.run, the project's convention (see test_handlers_commands.py).
"""

import asyncio
import json

from telegram.error import BadRequest, Forbidden, NetworkError, RetryAfter, TimedOut

from services.redis_backend import MemoryRedis
from services.retry_queue import (
    DEAD_LETTER_KEY,
    DEAD_LETTER_TTL_SECONDS,
    QUEUE_MAX_ENVELOPES,
    RETRY_QUEUE_KEY,
    backoff_delay,
    drain_due,
    enqueue,
    enqueue_sync,
    is_retryable,
)

FIXED_NOW = 1_754_000_000.0


def run(coro):
    return asyncio.run(coro)


class _Recorder:
    """A `send` callable that records calls and can be scripted to fail."""

    def __init__(self, fail: type[Exception] | None = None):
        self.fail = fail
        self.calls: list[tuple] = []

    async def __call__(self, chat_id, text, *, parse_mode=None, reply_markup=None):
        self.calls.append((chat_id, text, parse_mode, reply_markup))
        if self.fail is not None:
            raise self.fail(f"scripted {self.fail.__name__}")


class _Completer:
    """A `complete` callable that records completion payloads."""

    def __init__(self):
        self.calls: list[dict | None] = []

    async def __call__(self, payload):
        self.calls.append(payload)


def _seed_max_attempts_envelope(redis):
    redis.zadd(
        RETRY_QUEUE_KEY,
        {
            json.dumps(
                {
                    "chat_id": 1,
                    "text": "nudge",
                    "parse_mode": None,
                    "reply_markup": None,
                    "completion": None,
                    "attempts": 4,
                    "next_due_unix": FIXED_NOW,
                    "created_at": FIXED_NOW,
                }
            ): FIXED_NOW
        },
    )


class TestIsRetryable:
    def test_transient_errors_are_retryable(self):
        assert is_retryable(TimedOut("slow"))
        assert is_retryable(NetworkError("blip"))
        assert is_retryable(RetryAfter(retry_after=5))

    def test_permanent_errors_are_dropped(self):
        assert not is_retryable(Forbidden("blocked"))
        assert not is_retryable(BadRequest("bad message"))


class TestBackoff:
    def test_doubles_per_attempt(self):
        assert backoff_delay(1) == 30
        assert backoff_delay(2) == 60
        assert backoff_delay(3) == 120
        assert backoff_delay(4) == 240

    def test_capped_at_max_delay(self):
        assert backoff_delay(5) == 480
        assert backoff_delay(6) == 900  # 960 → capped at 15 min
        assert backoff_delay(10) == 900


class TestQueueRoundTrip:
    def test_enqueue_then_drain_sends_and_completes(self):
        redis = MemoryRedis(now=lambda: FIXED_NOW)
        recorder = _Recorder()
        completer = _Completer()

        assert run(
            enqueue(
                redis=redis,
                chat_id=123,
                text="nudge",
                parse_mode="HTML",
                completion={"type": "risk_alert", "day": "2026-08-03"},
                now=FIXED_NOW,
            )
        )
        assert redis.zcard(RETRY_QUEUE_KEY) == 1

        # Enqueued at now + backoff(1) = 30 s (the first retry honors the
        # documented schedule, not the next poll tick).
        member = redis.zrangebyscore(RETRY_QUEUE_KEY, "-inf", "+inf")[0]
        assert json.loads(member)["next_due_unix"] == FIXED_NOW + 30

        sent = run(
            drain_due(redis, send=recorder, complete=completer, now=FIXED_NOW + 30)
        )
        assert sent == 1
        assert recorder.calls == [(123, "nudge", "HTML", None)]
        assert completer.calls == [{"type": "risk_alert", "day": "2026-08-03"}]
        assert redis.zcard(RETRY_QUEUE_KEY) == 0

    def test_not_due_envelopes_are_left_alone(self):
        redis = MemoryRedis(now=lambda: FIXED_NOW)
        recorder = _Recorder()
        completer = _Completer()
        run(enqueue(redis=redis, chat_id=1, text="later", now=FIXED_NOW))
        # Future score (backoff for attempt 2): still not due now.
        member = redis.zrangebyscore(RETRY_QUEUE_KEY, "-inf", "+inf")[0]
        redis.zadd(RETRY_QUEUE_KEY, {member: FIXED_NOW + 60})
        # (nothing else to do — the drain below must leave it alone)

        sent = run(drain_due(redis, send=recorder, complete=completer, now=FIXED_NOW))
        assert sent == 0
        assert recorder.calls == []
        assert redis.zcard(RETRY_QUEUE_KEY) == 1

    def test_retryable_failure_requeues_with_attempt_and_backoff(self):
        redis = MemoryRedis(now=lambda: FIXED_NOW)
        recorder = _Recorder(fail=NetworkError)
        completer = _Completer()
        run(enqueue(redis=redis, chat_id=123, text="nudge", now=FIXED_NOW))
        payload = json.loads(redis.zrangebyscore(RETRY_QUEUE_KEY, "-inf", "+inf")[0])
        assert payload["attempts"] == 1
        assert payload["next_due_unix"] == FIXED_NOW + 30  # first retry at 30 s

        sent = run(
            drain_due(redis, send=recorder, complete=completer, now=FIXED_NOW + 30)
        )
        assert sent == 0
        # Re-queued with attempts=2, due at now + backoff(2) = 60s.
        payload = json.loads(redis.zrangebyscore(RETRY_QUEUE_KEY, "-inf", "+inf")[0])
        assert payload["attempts"] == 2
        assert payload["next_due_unix"] == FIXED_NOW + 90
        assert completer.calls == []  # never completed on failure

    def test_retry_after_overrides_backoff(self):
        redis = MemoryRedis(now=lambda: FIXED_NOW)
        completer = _Completer()

        async def send_429(chat_id, text, *, parse_mode=None, reply_markup=None):
            raise RetryAfter(retry_after=120)  # Telegram says: try again in 2 min

        run(enqueue(redis=redis, chat_id=1, text="nudge", now=FIXED_NOW))
        sent = run(
            drain_due(redis, send=send_429, complete=completer, now=FIXED_NOW + 30)
        )
        assert sent == 0
        payload = json.loads(redis.zrangebyscore(RETRY_QUEUE_KEY, "-inf", "+inf")[0])
        # RetryAfter (120) + 1 wins over the exponential backoff schedule.
        assert payload["next_due_unix"] == FIXED_NOW + 151


class TestDeadLetter:
    def test_exhausted_attempts_move_to_dead_letter(self):
        redis = MemoryRedis(now=lambda: FIXED_NOW)
        recorder = _Recorder(fail=NetworkError)
        completer = _Completer()
        _seed_max_attempts_envelope(redis)

        sent = run(drain_due(redis, send=recorder, complete=completer, now=FIXED_NOW))
        assert sent == 0
        assert redis.zcard(RETRY_QUEUE_KEY) == 0
        dead = redis.lrange(DEAD_LETTER_KEY)
        assert len(dead) == 1
        assert json.loads(dead[0])["attempts"] == 4

    def test_dead_letter_gets_seven_day_ttl(self):
        redis = MemoryRedis(now=lambda: FIXED_NOW)
        recorder = _Recorder(fail=NetworkError)
        completer = _Completer()
        _seed_max_attempts_envelope(redis)
        run(drain_due(redis, send=recorder, complete=completer, now=FIXED_NOW))
        assert redis._expire_calls.get(DEAD_LETTER_KEY) == DEAD_LETTER_TTL_SECONDS


class TestPoisonPill:
    def test_corrupt_envelope_removed_and_loop_continues(self):
        redis = MemoryRedis(now=lambda: FIXED_NOW)
        recorder = _Recorder()
        completer = _Completer()
        redis.zadd(RETRY_QUEUE_KEY, {"not-json{{{": FIXED_NOW})
        run(enqueue(redis=redis, chat_id=1, text="good", now=FIXED_NOW))

        sent = run(
            drain_due(redis, send=recorder, complete=completer, now=FIXED_NOW + 30)
        )
        assert sent == 1  # the good one still sent
        assert recorder.calls == [(1, "good", None, None)]
        assert redis.zcard(RETRY_QUEUE_KEY) == 0


class TestCircuitBreaker:
    def test_breaker_pauses_drain_after_five_failures(self):
        redis = MemoryRedis(now=lambda: FIXED_NOW)
        recorder = _Recorder(fail=NetworkError)
        completer = _Completer()
        for i in range(5):
            run(enqueue(redis=redis, chat_id=i, text=f"n{i}", now=FIXED_NOW))

        sent = run(
            drain_due(redis, send=recorder, complete=completer, now=FIXED_NOW + 30)
        )
        assert sent == 0
        # 5 failures → breaker open (until +30s+300s) → the next drain is a
        # no-op, and the mid-pass check stopped the loop after the 5th.
        run(enqueue(redis=redis, chat_id=99, text="after", now=FIXED_NOW + 40))
        sent2 = run(
            drain_due(redis, send=recorder, complete=completer, now=FIXED_NOW + 40)
        )
        assert sent2 == 0
        assert len(recorder.calls) == 5  # no sends after the breaker tripped


class TestQueueCap:
    def test_enqueue_drops_when_queue_full(self):
        redis = MemoryRedis(now=lambda: FIXED_NOW)
        for i in range(QUEUE_MAX_ENVELOPES):
            assert run(enqueue(redis=redis, chat_id=i, text=f"n{i}", now=FIXED_NOW))
        assert not run(enqueue(redis=redis, chat_id=999, text="over", now=FIXED_NOW))
        assert redis.zcard(RETRY_QUEUE_KEY) == QUEUE_MAX_ENVELOPES


class TestEnvelopeMarkup:
    def test_reply_markup_round_trips_as_dict(self):
        redis = MemoryRedis(now=lambda: FIXED_NOW)
        ok = enqueue_sync(
            redis,
            chat_id=1,
            text="x",
            reply_markup={"inline_keyboard": [[{"text": "✅", "callback_data": "go"}]]},
        )
        assert ok
        payload = json.loads(redis.zrangebyscore(RETRY_QUEUE_KEY, "-inf", "+inf")[0])
        assert payload["reply_markup"] == {
            "inline_keyboard": [[{"text": "✅", "callback_data": "go"}]]
        }
