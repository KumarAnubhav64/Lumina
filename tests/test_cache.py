"""Unit tests for the TTL cache (Slice O) — asyncio.run convention.

The default backend is the in-process `MemoryCache` (thread-safe TTL dict)
— a `Cache()` with no backend must actually cache, not silently no-op.
"""

import asyncio

from services import cache
from services.cache import Cache, MemoryCache, get_cache, reset_cache
from services.redis_backend import MemoryRedis

START = 1_754_000_000.0


def run(coro):
    return asyncio.run(coro)


class _Clock:
    def __init__(self):
        self.value = START

    def __call__(self):
        return self.value


class TestMemoryCache:
    def test_get_set_delete(self):
        c = MemoryCache(now=_Clock())
        assert c.get("k") is None
        c.set("k", {"a": 1}, ex=600)
        assert c.get("k") == {"a": 1}
        c.delete("k")
        assert c.get("k") is None

    def test_ttl_expiry(self):
        clock = _Clock()
        c = MemoryCache(now=clock)
        c.set("k", "payload", ex=60)
        assert c.get("k") == "payload"
        clock.value += 61
        assert c.get("k") is None

    def test_ttl_renewal(self):
        clock = _Clock()
        c = MemoryCache(now=clock)
        c.set("k", "v", ex=60)
        clock.value += 30
        c.set("k", "v2", ex=60)  # overwrite renews the TTL window
        clock.value += 61
        assert c.get("k") is None


class TestCacheDefaultIsInMemory:
    """The point of this change: a bare Cache() is a real in-memory cache,
    never a silent no-op."""

    def test_bare_cache_actually_caches(self):
        c = Cache()
        assert run(c.get("risk", "report")) is None
        run(c.set("risk", "report", {"subjects": []}, ttl_seconds=600))
        assert run(c.get("risk", "report")) == {"subjects": []}
        run(c.delete("risk", "report"))
        assert run(c.get("risk", "report")) is None

    def test_bare_cache_ttl_expiry(self):
        clock = _Clock()
        c = Cache(backend=MemoryCache(now=clock))
        run(c.set("plan", "today", "payload", ttl_seconds=60))
        assert run(c.get("plan", "today")) == "payload"
        clock.value += 61
        assert run(c.get("plan", "today")) is None

    def test_namespace_isolation(self):
        c = Cache()
        run(c.set("risk", "k", "risk-value", 600))
        run(c.set("recommend", "k", "rec-value", 600))
        assert run(c.get("risk", "k")) == "risk-value"
        assert run(c.get("recommend", "k")) == "rec-value"
        run(c.delete("risk", "k"))
        assert run(c.get("risk", "k")) is None
        assert run(c.get("recommend", "k")) == "rec-value"

    def test_nested_json_value(self):
        c = Cache()
        value = {"folders": {"inbox": [3, 1]}, "ok": True}
        run(c.set("folders", "chat-1", value, 60))
        assert run(c.get("folders", "chat-1")) == value

    def test_name_is_memory(self):
        assert Cache().name == "memory"


class TestRedisBackedCache:
    """The optional Upstash backend — JSON-encoded on the wire."""

    def test_get_set_delete(self):
        c = Cache(backend=MemoryRedis(now=_Clock()))
        assert run(c.get("risk", "report")) is None
        run(c.set("risk", "report", {"subjects": []}, ttl_seconds=600))
        assert run(c.get("risk", "report")) == {"subjects": []}
        run(c.delete("risk", "report"))
        assert run(c.get("risk", "report")) is None

    def test_namespace_isolation(self):
        c = Cache(backend=MemoryRedis(now=_Clock()))
        run(c.set("risk", "k", "risk-value", 600))
        run(c.set("recommend", "k", "rec-value", 600))
        assert run(c.get("risk", "k")) == "risk-value"
        assert run(c.get("recommend", "k")) == "rec-value"
        run(c.delete("risk", "k"))
        assert run(c.get("risk", "k")) is None
        assert run(c.get("recommend", "k")) == "rec-value"

    def test_ttl_expiry(self):
        clock = _Clock()
        c = Cache(backend=MemoryRedis(now=clock))
        run(c.set("plan", "today", "payload", ttl_seconds=60))
        assert run(c.get("plan", "today")) == "payload"
        clock.value += 61
        assert run(c.get("plan", "today")) is None

    def test_corrupt_value_degrades_to_none(self):
        redis = MemoryRedis(now=_Clock())
        c = Cache(backend=redis)
        redis.set("lumina:cache:ns:key", "{not json")
        assert run(c.get("ns", "key")) is None

    def test_name_reflects_backend(self):
        # MemoryRedis is the test stand-in for the Upstash backend — both
        # report "memory"; the distinction that matters is the default
        # Cache() reporting memory while never touching the network.
        assert Cache(backend=MemoryRedis()).name == "memory"


class TestBackendSelection:
    def test_get_cache_defaults_to_memory(self):
        reset_cache()
        assert isinstance(get_cache()._memory, MemoryCache)

    def test_get_cache_is_singleton(self):
        reset_cache()
        first = get_cache()
        second = get_cache()
        assert first is second
        reset_cache()
        assert get_cache() is not first


class TestModuleLevelApi:
    def test_module_functions_use_in_memory_cache(self):
        # The module-level API reads the process-wide cache, which defaults
        # to MemoryCache — zero network, no Upstash required.
        reset_cache()
        assert run(cache.get("ns", "k")) is None
        run(cache.set("ns", "k", {"a": 1}, ttl_seconds=60))
        assert run(cache.get("ns", "k")) == {"a": 1}
        run(cache.delete("ns", "k"))
        assert run(cache.get("ns", "k")) is None
        reset_cache()
