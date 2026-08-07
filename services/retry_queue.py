"""Durable send-retry queue for Lumina (Slice O).

Every bot send is fire-and-forget today — a nudge that fails (429, a
network blip, Telegram timing out during a cold start) is silently lost.
This module makes the trigger-loop sends *durable*: a failed send is
enqueued as a JSON envelope in a Redis sorted set scored by
`next_due_unix`, and a drainer re-sends it with exponential backoff.

Why Redis rather than an in-process buffer: Render free tier sleeps and
cold-starts, so retry state held in Python memory dies with the process.
Upstash serverless Redis (free tier, REST over HTTPS) survives that.

Design contracts (from docs/redis-retry-plan.md):

- `is_retryable` classifies the error: Forbidden (user blocked the bot)
  and BadRequest (malformed message) are permanent — dropped + logged,
  never queued. Everything else Telegram raises (timeouts, network
  blips, 429, 5xx, webhook conflicts) is transient — retried.
- Backoff: `min(BASE * 2^(attempts-1), MAX)` → 30 s, 60 s, 2 m, 4 m,
  capped at 15 m. A 429's `RetryAfter` value overrides the backoff.
- `RETRY_MAX_ATTEMPTS` failures → envelope moves to the dead-letter list.
- The drainer *leases* an envelope (zrem) before sending and re-adds it
  on failure, so a crash mid-drain can't double-send.
- Poison-pill guard: one corrupt envelope is removed + logged, never
  allowed to stall the loop.
- Circuit breaker: 5 consecutive send failures pauses the drainer for 5
  minutes (protects the API budget when Telegram is having a bad minute).
- The queue is capped (500 envelopes) and the dead-letter list carries a
  7-day TTL — bounds Upstash usage on the free tier.

`send` and `complete` are injected callables so this module stays free of
bot/telegram imports (bot/send.py wires the real send + dedupe marks).
"""

from __future__ import annotations

import asyncio
import json
import time
from typing import Awaitable, Callable

from telegram.error import BadRequest, Forbidden

from app.config import settings
from services.redis_backend import RedisLike, get_redis, log_redis_issue

RETRY_QUEUE_KEY = "lumina:retry"
DEAD_LETTER_KEY = "lumina:retry:dead"
DEAD_LETTER_TTL_SECONDS = 7 * 24 * 3600
QUEUE_MAX_ENVELOPES = 500
BREAKER_THRESHOLD = 5
BREAKER_COOLDOWN_SECONDS = 300

# Circuit-breaker state (in-process; single Render instance today).
_breaker_failures = 0
_breaker_open_until = 0.0
last_drain_unix = 0.0


def is_retryable(error: BaseException) -> bool:
    """True → transient (worth a retry); False → permanent (drop + log).

    Forbidden and BadRequest will never succeed on retry — retrying them
    is spam forever. Everything else Telegram raises (timeouts, network
    blips, 429, 5xx, conflicts) is transient.
    """
    return not isinstance(error, (Forbidden, BadRequest))


def backoff_delay(attempt: int) -> int:
    """Seconds to wait before retry `attempt` (1-indexed): 30, 60, 120, 240… capped."""
    return min(
        settings.RETRY_BASE_DELAY * 2 ** (attempt - 1), settings.RETRY_MAX_DELAY
    )


def envelope(
    chat_id: int,
    *,
    text: str,
    parse_mode: str | None = None,
    reply_markup: dict | None = None,
    completion: dict | None = None,
    attempts: int = 1,
    now: float | None = None,
) -> str:
    """Serialize one queued send as JSON (the sorted-set member)."""
    now = now if now is not None else time.time()
    return json.dumps(
        {
            "chat_id": chat_id,
            "text": text,
            "parse_mode": parse_mode,
            "reply_markup": reply_markup,
            "completion": completion,
            "attempts": attempts,
            "next_due_unix": now + backoff_delay(attempts),
            "created_at": now,
        }
    )


def enqueue_sync(
    redis: RedisLike,
    *,
    chat_id: int,
    text: str,
    parse_mode: str | None = None,
    reply_markup: dict | None = None,
    completion: dict | None = None,
    attempts: int = 1,
    now: float | None = None,
) -> bool:
    """Push an envelope (fire-and-forget from the caller's perspective).

    Returns False when the queue is full (dropped + logged) or Redis is
    unreachable (degraded — same behavior as today, the send is just
    lost, nothing crashes).
    """
    now = now if now is not None else time.time()
    try:
        if redis.zcard(RETRY_QUEUE_KEY) >= QUEUE_MAX_ENVELOPES:
            print(f"retry dropped chat={chat_id} reason=queue_full", flush=True)
            return False
        member = envelope(
            chat_id,
            text=text,
            parse_mode=parse_mode,
            reply_markup=reply_markup,
            completion=completion,
            attempts=attempts,
            now=now,
        )
        payload = json.loads(member)
        # Score at now + backoff so the FIRST retry honors the documented
        # schedule too (30 s, 60 s, 2 m, …) instead of firing on the next
        # poll tick. `attempts` is the retry count this envelope represents.
        redis.zadd(RETRY_QUEUE_KEY, {member: payload["next_due_unix"]})
        return True
    except Exception as exc:
        log_redis_issue("retry enqueue", exc)
        return False


async def enqueue(
    redis: RedisLike | None = None,
    **kwargs,
) -> bool:
    """Async enqueue (the sync REST call runs in a worker thread)."""
    redis = redis or get_redis()
    return await asyncio.to_thread(enqueue_sync, redis, **kwargs)


def _breaker_allows(now: float) -> bool:
    return now >= _breaker_open_until


def _record_failure(now: float) -> None:
    global _breaker_failures, _breaker_open_until
    _breaker_failures += 1
    if _breaker_failures >= BREAKER_THRESHOLD:
        _breaker_open_until = now + BREAKER_COOLDOWN_SECONDS
        print(
            f"retry breaker OPEN until unix={int(_breaker_open_until)}",
            flush=True,
        )
        _breaker_failures = 0


def _record_success() -> None:
    global _breaker_failures
    _breaker_failures = 0


def _dead_letter(redis: RedisLike, member: str) -> None:
    redis.rpush(DEAD_LETTER_KEY, member)
    redis.expire(DEAD_LETTER_KEY, DEAD_LETTER_TTL_SECONDS)


async def drain_due(
    redis: RedisLike | None = None,
    *,
    send: Callable[..., Awaitable[None]],
    complete: Callable[[dict | None], Awaitable[None]],
    now: float | None = None,
) -> int:
    """Re-send every envelope that is due (score <= now). Returns count sent.

    `send(chat_id, text, parse_mode, reply_markup)` must raise
    `telegram.error.TelegramError` on failure. `complete(payload)` runs
    the post-send dedupe (`mark_*_sent`) after a confirmed success.

    Lease semantics: each member is zrem'd *before* sending, then
    re-added on retryable failure — a crash mid-send can't double-deliver.
    """
    global last_drain_unix
    redis = redis or get_redis()
    now = now if now is not None else time.time()
    last_drain_unix = now

    if not _breaker_allows(now):
        return 0

    try:
        due = redis.zrangebyscore(RETRY_QUEUE_KEY, "-inf", now)
    except Exception as exc:
        log_redis_issue("retry drain", exc)
        return 0

    sent = 0
    for member in due:
        try:
            payload = json.loads(member)
        except (ValueError, TypeError):
            # Poison pill: remove + log, never stall the loop.
            try:
                redis.zrem(RETRY_QUEUE_KEY, member)
            except Exception:
                pass
            print("retry dropped reason=corrupt_envelope", flush=True)
            continue

        chat_id = payload["chat_id"]
        # Lease: remove before sending; re-add on failure.
        try:
            redis.zrem(RETRY_QUEUE_KEY, member)
        except Exception as exc:
            log_redis_issue("retry lease", exc)
            return sent

        try:
            await send(
                chat_id,
                payload["text"],
                parse_mode=payload.get("parse_mode"),
                reply_markup=payload.get("reply_markup"),
            )
        except Exception as exc:
            _record_failure(now)
            # Breaker just tripped → stop the pass now, not just the next
            # one: 5 consecutive failures pause the drainer for 5 minutes.
            if not _breaker_allows(now):
                return sent
            attempts = payload.get("attempts", 1) + 1
            if is_retryable(exc) and attempts <= settings.RETRY_MAX_ATTEMPTS:
                # 429 RetryAfter overrides the backoff schedule; otherwise
                # exponential backoff (30s, 60s, 2m, 4m, … capped at 15m).
                retry_after = getattr(exc, "retry_after", None)
                if isinstance(retry_after, (int, float)) and retry_after > 0:
                    delay = float(retry_after) + 1
                else:
                    delay = backoff_delay(attempts)
                payload["attempts"] = attempts
                payload["next_due_unix"] = now + delay
                try:
                    redis.zadd(RETRY_QUEUE_KEY, {json.dumps(payload): payload["next_due_unix"]})
                    print(
                        f"retry queued chat={chat_id} attempt={attempts} delay={int(delay)}s",
                        flush=True,
                    )
                except Exception as redis_exc:
                    log_redis_issue("retry requeue", redis_exc)
            else:
                try:
                    _dead_letter(redis, member)
                except Exception as redis_exc:
                    log_redis_issue("retry dead-letter", redis_exc)
                reason = "exhausted" if is_retryable(exc) else "dropped"
                print(
                    f"retry {reason} chat={chat_id} attempts={attempts} "
                    f"error={type(exc).__name__}",
                    flush=True,
                )
            continue

        # Confirmed success: run the dedupe completion, reset the breaker.
        _record_success()
        sent += 1
        print(f"retry sent chat={chat_id}", flush=True)
        try:
            await complete(payload.get("completion"))
        except Exception as exc:
            print(f"WARNING: retry completion failed chat={chat_id}: {exc}", flush=True)
    return sent


def reset_queue_state() -> None:
    """Reset breaker + last-drain bookkeeping (tests only)."""
    global _breaker_failures, _breaker_open_until, last_drain_unix
    _breaker_failures = 0
    _breaker_open_until = 0.0
    last_drain_unix = 0.0
