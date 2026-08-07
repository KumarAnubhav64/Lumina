"""TTL cache for Lumina — the `multi-user-plan.md §5` seam, now real.

Namespace-keyed get/set/delete with TTL. **The default backend is
in-memory** (`MemoryCache` — a thread-safe TTL dict). Per
`multi-user-plan.md §5`: *"one Render instance ⇒ in-process cache is
correct and costs nothing"* — it's faster than a REST round-trip and uses
zero of Upstash's free-tier command budget. The durable send-retry queue
keeps Upstash (it needs durability across the free instance's sleep); the
cache doesn't.

A Redis-backed cache remains available behind the same `Cache` interface
(`Cache(backend=get_redis())` — Upstash) for the future multi-instance
slice, when shared state becomes necessary. Same code path, no API change.

Rules (from docs/redis-retry-plan.md §3):

- Keys: `lumina:cache:<namespace>:<key>` — namespaces are already
  per-user/chat where relevant, so tenancy is safe by construction.
- Never cache user content, only computed derivatives (same rule as §5).
- A cache is an optimization: on any backend error the callers must
  compute fresh. `get` degrades to None, `set`/`delete` degrade to
  no-ops, all logged once.
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from typing import Any

from services.redis_backend import RedisLike, log_redis_issue

PREFIX = "lumina:cache"


def _key(namespace: str, key: str) -> str:
    return f"{PREFIX}:{namespace}:{key}"


class MemoryCache:
    """Thread-safe in-process TTL cache — Lumina's default backend.

    Values are stored as-is (no JSON round-trip; we're already in
    process). TTL is honored with an injectable clock so tests are
    deterministic.
    """

    name = "memory"

    def __init__(self, now=None) -> None:
        self._now = now or time.time
        self._data: dict[str, tuple[Any, float | None]] = {}  # key -> (value, expires_at)
        self._lock = threading.Lock()

    def get(self, key: str) -> Any | None:
        with self._lock:
            entry = self._data.get(key)
            if entry is None:
                return None
            value, expires_at = entry
            if expires_at is not None and self._now() >= expires_at:
                del self._data[key]
                return None
            return value

    def set(self, key: str, value: Any, ex: int | None = None) -> None:
        with self._lock:
            expires_at = self._now() + ex if ex is not None else None
            self._data[key] = (value, expires_at)

    def delete(self, key: str) -> None:
        with self._lock:
            self._data.pop(key, None)


class Cache:
    """Namespace-keyed TTL cache over one backend.

    Defaults to the in-process `MemoryCache`. Pass a `RedisLike` backend
    (e.g. `get_redis()` — Upstash) for the multi-instance future; values
    are then JSON-encoded for the wire.
    """

    def __init__(self, backend: RedisLike | MemoryCache | None = None) -> None:
        if isinstance(backend, MemoryCache) or backend is None:
            self._memory: MemoryCache | None = backend or MemoryCache()
            self._redis: RedisLike | None = None
        else:
            self._memory = None
            self._redis = backend

    @property
    def name(self) -> str:
        """Backend name for /healthz: "memory" (default) or the redis name."""
        if self._redis is not None:
            return self._redis.name
        return "memory"

    async def get(self, namespace: str, key: str) -> Any | None:
        k = _key(namespace, key)
        if self._memory is not None:
            return self._memory.get(k)
        # Invariant: `_memory is None` ⟹ `_redis is not None` (see __init__).
        try:
            raw = await asyncio.to_thread(self._redis.get, k)  # type: ignore[union-attr]
        except Exception as exc:
            log_redis_issue(f"cache get {namespace}", exc)
            return None
        if raw is None:
            return None
        try:
            return json.loads(raw)
        except (ValueError, TypeError):
            return None

    async def set(self, namespace: str, key: str, value: Any, ttl_seconds: int) -> None:
        k = _key(namespace, key)
        if self._memory is not None:
            self._memory.set(k, value, ex=ttl_seconds)
            return
        try:
            await asyncio.to_thread(self._redis.set, k, json.dumps(value), ttl_seconds)  # type: ignore[union-attr]
        except Exception as exc:
            log_redis_issue(f"cache set {namespace}", exc)

    async def delete(self, namespace: str, key: str) -> None:
        k = _key(namespace, key)
        if self._memory is not None:
            self._memory.delete(k)
            return
        try:
            await asyncio.to_thread(self._redis.delete, k)  # type: ignore[union-attr]
        except Exception as exc:
            log_redis_issue(f"cache delete {namespace}", exc)


_cache: Cache | None = None


def get_cache() -> Cache:
    """The process-wide cache — in-memory by default (single instance)."""
    global _cache
    if _cache is None:
        _cache = Cache()
    return _cache


def reset_cache() -> None:
    """Forget the process-wide cache (tests)."""
    global _cache
    _cache = None


async def get(namespace: str, key: str) -> Any | None:
    """Fetch a cached value, or None on miss/error."""
    return await get_cache().get(namespace, key)


async def set(namespace: str, key: str, value: Any, ttl_seconds: int) -> None:
    """Store a value with a TTL. No-op (logged) on error."""
    await get_cache().set(namespace, key, value, ttl_seconds)


async def delete(namespace: str, key: str) -> None:
    """Invalidate a cached value. No-op (logged) on error."""
    await get_cache().delete(namespace, key)
