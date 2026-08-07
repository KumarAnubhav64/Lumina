"""Tiny Redis abstraction for Slice O — the one injected seam.

Both the durable send-retry queue (`services.retry_queue`) and the TTL
cache (`services.cache`) talk to this single interface, so tests run
against `MemoryRedis` (zero network) and production runs against Upstash
serverless Redis ($0 free tier — REST over HTTPS, no open port needed on
the free Render instance).

The interface is deliberately *sync*: the bot is async, so async call
sites wrap the calls in `asyncio.to_thread(...)`. One HTTPS round-trip to
Upstash's edge is cheap and never blocks the event loop.
"""

from __future__ import annotations

import threading
import time
from typing import Protocol

from app.config import settings


class RedisLike(Protocol):
    """The slice of Redis the bot actually uses."""

    name: str  # "upstash" | "memory" — surfaced by /healthz

    def get(self, key: str) -> str | None: ...
    def set(self, key: str, value: str, ex: int | None = None) -> None: ...
    def delete(self, key: str) -> None: ...
    def zadd(self, key: str, members: dict[str, float]) -> None: ...
    def zrangebyscore(self, key: str, min: str | float, max: str | float) -> list[str]: ...
    def zrem(self, key: str, *members: str) -> None: ...
    def zcard(self, key: str) -> int: ...
    def rpush(self, key: str, *values: str) -> None: ...
    def expire(self, key: str, seconds: int) -> None: ...


class UpstashRedis:
    """1:1 sync passthrough to Upstash serverless Redis."""

    name = "upstash"

    def __init__(self, client=None) -> None:
        if client is None:
            from upstash_redis import Redis

            client = Redis(
                url=settings.UPSTASH_REDIS_REST_URL,
                token=settings.UPSTASH_REDIS_REST_TOKEN,
            )
        self._client = client

    def get(self, key: str) -> str | None:
        return self._client.get(key)

    def set(self, key: str, value: str, ex: int | None = None) -> None:
        self._client.set(key, value, ex=ex)

    def delete(self, key: str) -> None:
        self._client.delete(key)

    def zadd(self, key: str, members: dict[str, float]) -> None:
        self._client.zadd(key, members)

    def zrangebyscore(self, key: str, min: str | float, max: str | float) -> list[str]:
        return self._client.zrangebyscore(key, min, max)

    def zrem(self, key: str, *members: str) -> None:
        self._client.zrem(key, *members)

    def zcard(self, key: str) -> int:
        return self._client.zcard(key)

    def rpush(self, key: str, *values: str) -> None:
        self._client.rpush(key, *values)

    def expire(self, key: str, seconds: int) -> None:
        self._client.expire(key, seconds)


class MemoryRedis:
    """Thread-safe dict-backed stand-in — local dev, tests, degraded mode.

    TTLs are honored via `ex` on set/expire and a monotonic-ish wall clock
    (injectable for tests). Enough fidelity for the queue + cache surfaces.
    """

    name = "memory"

    def __init__(self, now=None) -> None:
        self._now = now or time.time
        self._strings: dict[str, tuple[str, float | None]] = {}  # key -> (value, expires_at)
        self._zsets: dict[str, dict[str, float]] = {}  # key -> member -> score
        self._lists: dict[str, list[str]] = {}
        self._expire_calls: dict[str, int] = {}  # key -> seconds (recorded, for tests)
        self._lock = threading.Lock()

    # --- string ops ---------------------------------------------------------

    def get(self, key: str) -> str | None:
        with self._lock:
            entry = self._strings.get(key)
            if entry is None:
                return None
            value, expires_at = entry
            if expires_at is not None and self._now() >= expires_at:
                del self._strings[key]
                return None
            return value

    def set(self, key: str, value: str, ex: int | None = None) -> None:
        with self._lock:
            expires_at = self._now() + ex if ex is not None else None
            self._strings[key] = (value, expires_at)

    def delete(self, key: str) -> None:
        with self._lock:
            self._strings.pop(key, None)
            self._zsets.pop(key, None)
            self._lists.pop(key, None)

    def expire(self, key: str, seconds: int) -> None:
        with self._lock:
            self._expire_calls[key] = seconds
            if key in self._strings:
                _, _expires = self._strings[key]
                self._strings[key] = (self._strings[key][0], self._now() + seconds)

    # --- sorted-set ops ------------------------------------------------------

    def zadd(self, key: str, members: dict[str, float]) -> None:
        with self._lock:
            self._zsets.setdefault(key, {}).update(members)

    def zrangebyscore(self, key: str, min: str | float, max: str | float) -> list[str]:
        with self._lock:
            zset = self._zsets.get(key, {})
            lo = -float("inf") if min == "-inf" else float(min)
            hi = float("inf") if max == "+inf" else float(max)
            return [
                member
                for member, score in sorted(zset.items(), key=lambda kv: kv[1])
                if lo <= score <= hi
            ]

    def zrem(self, key: str, *members: str) -> None:
        with self._lock:
            zset = self._zsets.get(key)
            if zset is not None:
                for member in members:
                    zset.pop(member, None)

    def zcard(self, key: str) -> int:
        with self._lock:
            return len(self._zsets.get(key, {}))

    # --- list ops -------------------------------------------------------------

    def rpush(self, key: str, *values: str) -> None:
        with self._lock:
            self._lists.setdefault(key, []).extend(values)

    def lrange(self, key: str, start: int = 0, stop: int = -1) -> list[str]:
        with self._lock:
            return self._lists.get(key, [])[start:stop if stop >= 0 else None]


_redis: RedisLike | None = None
_degraded_logged = False


def get_redis() -> RedisLike:
    """The process-wide backend: Upstash when configured, else in-memory.

    Constructing the Upstash client does not touch the network (calls are
    lazy), so this never blocks. Degradation is graceful: if the package
    is missing or construction fails, fall back to memory and log once.
    """
    global _redis
    if _redis is None:
        if settings.UPSTASH_REDIS_REST_URL and settings.UPSTASH_REDIS_REST_TOKEN:
            try:
                _redis = UpstashRedis()
                print("lumina: redis backend = upstash", flush=True)
            except Exception as exc:  # pragma: no cover - env-dependent
                print(f"WARNING: Upstash init failed ({exc}); using in-memory", flush=True)
                _redis = MemoryRedis()
        else:
            _redis = MemoryRedis()
    return _redis


def reset_redis() -> None:
    """Forget the cached backend (tests, re-config)."""
    global _redis
    _redis = None


def log_redis_issue(context: str, exc: Exception) -> None:
    """Log an operational Redis error once per process, then keep going.

    The bot must never crash or block because the cache/queue is down —
    the retry queue degrades to today's fire-and-forget behavior and the
    cache degrades to computing fresh.
    """
    global _degraded_logged
    if not _degraded_logged:
        print(f"WARNING: Redis unavailable ({context}): {exc}; degrading gracefully", flush=True)
        _degraded_logged = True
