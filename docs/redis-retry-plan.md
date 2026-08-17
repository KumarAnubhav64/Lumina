# Lumina — Durable Send-Retry Queue + Redis Cache (Slice O)

> **Status: IMPLEMENTED (queue + cache layer built, wired, tested — 705+
> tests green).** Branch: `multi-user` (the working branch — same as every
> recent slice).
>
> Implements the two choices from the 2026-08-06 decision: **durable
> send-retry queue** on **Upstash** serverless Redis (free tier, $0), with
> the **cache in-memory by default** (thread-safe TTL dict — per
> `multi-user-plan §5`: one Render instance ⇒ in-process cache is correct
> and costs nothing; Upstash stays reserved for the durable queue).
>
> Built 2026-08-07: `services/retry_queue.py` + `services/redis_backend.py`
> (Upstash/Memory behind one injected `RedisLike` interface) +
> `services/cache.py` (`MemoryCache` default · optional Redis backend) +
> `bot/send.py::send_guarded`; the 5 trigger loops in `bot/main.py` now
> send through the guarded wrapper with completion payloads, the drainer
> runs on the PTB job queue + at boot + on webhook pushes, `/healthz`
> reports `queue_depth`/`queue_backend`/`cache_backend`/`last_drain_unix`.
> Cache *users* (risk report, `/recommend`, plan, folders) are the remaining
> wiring step — the layer is built and tested, nothing consumes it yet.
>
> Companion docs: [`multi-user-plan.md`](multi-user-plan.md) (the `cache.py`
> seam it designs in §5 is exactly what this slice builds) ·
> [`tradeoffs.md`](tradeoffs.md) · [`architecture.md`](architecture.md).

---

## 0. Why (and what's broken today)

Every message the bot sends is **fire-and-forget**. `bot/main.py`'s
`error_handler` only `print`s the error:

```python
async def error_handler(update, context):
    print(f"ERROR in update {update}: {context.error}", flush=True)
```

There is **no retry anywhere**. A nudge that fails — a 429, a network
blip, Telegram's API timing out during the free instance's cold start —
is silently lost. The 15-min trigger loop may re-fire it later, but by
then the class is over / the gap is gone, so the product's *core value*
(the right nudge at the right minute) is exactly what gets dropped.

Why Redis rather than an in-process retry buffer: Render free tier
**sleeps after ~15 idle minutes and cold-starts in ~30 s**. Any retry
state held in Python memory is gone on sleep/restart. Durability
requires external state — and Upstash serverless Redis is the $0 fit
(REST over HTTPS, **no open port** needed on a free Render instance,
free tier). This also *validates the pre-designed seam* from
`multi-user-plan.md §5` ("when we ever need shared state, Redis drops
in behind the same interface") — one slice pays for both.

**Non-negotiables (from `tradeoffs.md §11`):** total cost stays $0 ·
everything degrades gracefully · no migration (this slice touches no DB) ·
tests never hit the network.

---

## 1. The shape — two layers, one connection

| Layer | File | Job |
| --- | --- | --- |
| A — **Retry queue** | `services/retry_queue.py` | Durable re-send of failed messages, with backoff |
| B — **Cache** | `services/cache.py` | The `multi-user-plan §5` TTL cache, now Redis-backed |

Both talk to the same Upstash client through a **tiny injected
interface**, so:

- tests use a dict-based `FakeRedis` (zero network, stays behind the
  existing ≥80% coverage gate),
- local dev runs with no credentials (in-memory fallback),
- production uses Upstash (real client).

```python
# The interface both backends implement (REST client and fake alike):
class RedisLike:
    def get(self, key: str) -> str | None: ...
    def set(self, key: str, value: str, ex: int | None = None) -> None: ...
    def delete(self, key: str) -> None: ...
    def zadd(self, key: str, members: dict[str, float]) -> None: ...   # member -> score
    def zrangebyscore(self, key: str, min: float, max: float) -> list[str]: ...
    def zrem(self, key: str, *members: str) -> None: ...
```

Upstash client: `upstash-redis` package (`pip`/`uv`), sync client,
`Redis.from_env()` reads `UPSTASH_REDIS_REST_URL` + `UPSTASH_REDIS_REST_TOKEN`.
Because the bot is async (PTB), wrap the sync REST calls in
`asyncio.to_thread(...)` — a single HTTPS round-trip to Upstash's edge,
cheap and won't block the event loop.

---

## 2. The retry queue (the centerpiece)

### 2.1 Key scheme

```
lumina:retry          → Redis sorted set, score = next_due_unix (float epoch)
lumina:retry:dead     → list, envelopes that exhausted their attempts
lumina:cache:<ns>:<key> → plain strings with TTL (layer B)
```

Envelope = JSON string stored as the sorted-set member:

```json
{
  "chat_id": 123456,
  "text": "...",
  "parse_mode": "HTML",
  "reply_markup": {"inline_keyboard": [...]},
  "attempts": 1,
  "next_due_unix": 1754550000.0,
  "created_at": 1754549000.0,
  "completion": {"type": "attendance_prompt", "subject_code": "CS101", "day": "2026-08-08"}
}
```

`completion` is the dedupe contract (see §2.4).

### 2.2 The classifier — retryable vs permanent

The wrapper classifies every `TelegramError` before enqueueing:

| Error | Verdict |
| --- | --- |
| `TimedOut`, `NetworkError`, `RetryAfter` (429) | ✅ retry — transient |
| `TelegramError` 5xx / `Conflict` (webhook race) | ✅ retry |
| `Forbidden` (user blocked the bot) | ❌ **drop + log** — retrying is spam forever |
| `BadRequest` (malformed message) | ❌ **drop + log** — a bug, retrying won't fix it |

Classifier lives in `services/retry_queue.py` as a pure function
`is_retryable(error) -> bool` — trivially unit-testable.

### 2.3 Backoff

- Delay per attempt: `min(RETRY_BASE_DELAY * 2^(attempts-1), RETRY_MAX_DELAY)`
  → 30 s, 60 s, 2 m, 4 m, … capped at 15 m.
- 429 `RetryAfter` overrides: `next_due = now + retry_after + 1`.
- `RETRY_MAX_ATTEMPTS = 4` → on the last failure, envelope moves to the
  dead-letter list + a log line (`retry exhausted chat=… attempts=4`).
- **Durability across sleep:** the queue sits in Redis; the drainer runs
  on the PTB job queue, so it only runs while the instance is awake —
  which is exactly when a re-send has a chance of succeeding. Sleeping
  with 3 attempts pending is *fine*; they're still due when it wakes.

### 2.4 The send wrapper + the dedupe contract

New `bot/send.py`:

```python
async def send_guarded(context, chat_id, *, text, reply_markup=None,
                       parse_mode=None, completion=None) -> None:
    try:
        await context.bot.send_message(chat_id, text, reply_markup=reply_markup,
                                       parse_mode=parse_mode)
        await run_completion(completion)          # mark_*_sent etc.
    except TelegramError as exc:
        if is_retryable(exc):
            await enqueue(envelope(chat_id, text, ...))   # via to_thread
        else:
            log_dropped(chat_id, exc)             # Forbidden/BadRequest
```

`completion` is **only run on confirmed success** — never on enqueue —
so the existing "mark after send" dedupe stays exactly as strong as
today. The drainer runs the same `run_completion` after a successful
re-send (it opens a `SessionLocal` and calls the same `mark_*`/flow
functions by `completion.type`). **Result: no double-nudges, no lost
marks** — the queue is a drop-in for the send, not an extra fire.

### 2.5 The drainer

`bot/main.py` gets one more repeating job (interval `RETRY_POLL_SECONDS
= 20`, started alongside `check_triggers`):

```python
async def drain_retry_queue(context):
    due = await zrangebyscore_lt_now("lumina:retry")     # score <= now
    for env_json in due:
        env = json.loads(env_json)
        ok = await send_guarded(context, env["chat_id"], ...)  # no completion on retry path? no —
        # on success: zrem + run_completion(env["completion"])
        # on retryable failure: zadd back with attempts+1 / next backoff
        # on non-retryable: zrem + dead-letter + log
```

Guard against reprocessing the same member twice (a message due at `T`
while a previous drain is still running): zrem *before* sending (lease
semantics) and re-add on failure. Single instance today, so this is a
belt-and-braces rule, not a lock.

### 2.6 Call sites — migrate in priority order

1. **`bot/main.py :: check_triggers` — all 5 loops** (attendance
   prompts, gap asks, gap reminders, risk alert, weekly digest). This is
   the core value and the 5 most failure-sensitive sends. Each loop's
   `send_message` + `mark_*_sent` collapses into one
   `send_guarded(..., completion=...)`.
2. **`error_handler`** — upgraded to log with context (chat/update id)
   and keep the bot alive; unchanged in spirit.
3. **Handler reply paths (stretch, same morning if time permits)** —
   `update.effective_message.reply_text(...)` in `bot/handlers.py`
   (~30 sites). A `reply_guarded(update, context, ...)` wrapper, migrated
   per command; replies are lower-stakes than nudges (the user is
   watching and will re-run the command).

---

## 3. The cache layer (validates the §5 seam)

`services/cache.py` — exactly the interface `multi-user-plan §5` names:

```python
cache.get(namespace, key)          # -> value | None
cache.set(namespace, key, value, ttl_seconds)
cache.delete(namespace, key)
```

- Keys: `lumina:cache:<namespace>:<key>` (namespace is already
  per-user/chat where relevant, so it's tenancy-safe by construction).
- Backends behind one flag:
  - **default → `MemoryCache`** (thread-safe in-process TTL dict) —
    always available, zero network, zero Upstash command budget. One
    Render instance ⇒ in-process cache is correct and costs nothing
    (`multi-user-plan §5`); the retry queue owns Upstash for durability.
  - optional → `Cache(backend=get_redis())` (Upstash) for the future
    multi-instance slice when shared state becomes necessary — same
    interface, JSON-encoded on the wire, no API change.
- First users (from the §5 TTL table):

  | Data | TTL | Call site |
  | --- | --- | --- |
  | Attendance risk report | 10 min | `risk_report(db)` — `/report`, `/academic`, trigger loop |
  | `/recommend` situation | 5 min | `build_situation` |
  | Today's plan | 1 min | `plan_for_day` |
  | Idea folder tree | 1 min | `folder_summary` |

- Invalidation where cheap: attendance-log writes `cache.delete("risk", …)`.
  Otherwise the short TTL is the safety net. Never cache user content —
  only computed derivatives (same rule as §5).

---

## 4. Config & deploy (no DB migration)

**Env vars** (add to `.env` locally, `.env.example`, and `render.yaml`):

```
UPSTASH_REDIS_REST_URL=   # from https://console.upstash.com → database → REST API
UPSTASH_REDIS_REST_TOKEN=
RETRY_BASE_DELAY=30       # seconds, first retry
RETRY_MAX_DELAY=900       # 15 min cap
RETRY_MAX_ATTEMPTS=4
RETRY_POLL_SECONDS=20
```

**Dependency** (one line, uv-managed):

```
uv add upstash-redis
uv export --frozen --no-dev --no-hashes -o requirements.txt   # regenerate (file is autogenerated)
```

**Graceful degradation rules:**
- Redis unconfigured / unreachable / rate-limited → log once, behave
  exactly like today (fire-and-forget). Never crash, never block sends.
- Cache miss on Redis error → compute fresh (a cache is an
  optimization; correctness never depends on it).
- The bot is **never slower** for it: enqueue/cache writes are `to_thread`
  REST calls; nothing synchronous sits in the hot path.

---

## 5. Test plan (all offline)

New tests in `tests/` (existing style — pure logic, no network):

| Test file | Covers |
| --- | --- |
| `test_retry_queue.py` | `is_retryable` table (429 → True, Forbidden → False, BadRequest → False); backoff math (attempt 1→30 s, attempt 3→2 m, 429 RetryAfter override, cap at 15 m); enqueue→drain round-trip on `FakeRedis`; max-attempts → dead-letter; zrem-before-send lease; **poison-pill** (corrupt envelope logged + removed, loop continues); **circuit breaker** (5 fails → cooldown pause); **queue cap**; **dead-letter TTL** |
| `test_cache.py` | get/set/delete with TTL expiry (fake clock), namespace isolation, Upstash-vs-memory backend selection, missing-key → None |
| `test_send_guarded.py` | monkeypatched `context.bot.send_message` raising `NetworkError` → envelope lands in the queue + `mark_*` NOT run; success → `mark_*` run, nothing queued; `Forbidden` → dropped + logged |
| `test_bot_triggers.py` (extend) | a failing nudge re-sends via the drainer and completes its dedupe mark exactly once |

Existing 676 tests stay green; coverage gate stays ≥80%.

---

## 6. Rollout & verification (tomorrow morning)

1. **0:00 — Scaffold:** `services/retry_queue.py` + `services/cache.py`
   + `bot/send.py` + tests with `FakeRedis` (incl. poison-pill, circuit
   breaker, queue cap). All offline tests green.
2. **0:20 — Wire the trigger loop** (`check_triggers` → `send_guarded`
   with completions) + drainer job + **boot-time sweep** in
   `start_webhook` + upgraded `error_handler`. Full suite green.
3. **0:40 — Real Upstash:** create the free DB at console.upstash.com,
   copy `UPSTASH_REDIS_REST_URL`/`TOKEN` into `.env`. Manual check:
   `uv run python -c` a cache set/get round-trip against real Upstash.
4. **1:00 — Deploy:** add env vars to Render, push `multi-user` →
   `master` (per usual flow), watch logs for `retry exhausted` /
   `dropped` lines. Nudge discipline test: block the bot briefly, unblock
   — confirm the queued nudge arrives after backoff.
5. **1:20 — Cache wiring** (if energy remains): risk report first, then
   `/recommend`; watch Render logs for cache-hit lines.
6. **1:40 — Fail-safety sweep** (as energy allows): `/healthz`
   `queue_depth` + `last_drain_unix`, structured retry log lines, the
   weekly self-backup document.
6. **Stretch (later slice):** handler `reply_guarded` migration; dead-letter
   dashboard via Upstash console; per-user retry budgets once §N tenancy lands.

---

## 7. Production-grade hardening (single-user fail-safety)

The queue above gets you *durability*. These make it *dependable* — all
$0, all small, ordered by value/effort.

### 7.1 Queue fail-safety (in this slice)

1. **Poison-pill guard** — the drainer wraps each envelope in its own
   try/except: a corrupt JSON member is `zrem`'d + logged, never allowed
   to block the loop. One bad envelope can't stall every nudge.
2. **Boot-time recovery** — right after webhook registration in
   `bot.main.start_webhook`, sweep `lumina:retry` for due items
   immediately. A nudge queued 20 minutes ago while the instance slept
   fires within seconds of waking — not on the next 20-s tick.
3. **Circuit breaker (global)** — after 5 consecutive send failures the
   drainer pauses for a 5-min cooldown (resets on first success).
   Per-message backoff protects an individual message; this protects the
   API call budget when Telegram is having a bad minute.
4. **Dead-letter hygiene** — `lumina:retry:dead` gets a 7-day TTL;
   the live queue is capped (500 envelopes, `zcard` check before
   enqueue). Bounds Upstash usage and keeps the console view readable.
5. **Budget math (the free tier is huge for this)** — Upstash free:
   **256 MB storage · 10 GB/mo bandwidth · 500K commands/mo**. Single-user
   estimate: ~10–40 Redis ops/day (2–4 per send) ≈ **1–2K commands/mo**.
   Even a bad day is <1% of the free budget. The cache is in-memory by
   default, so it costs zero commands; only the queue touches Upstash.
6. **Optional redundant trigger** — the 20-s repeating job is the primary
   drainer; calling the same `drain()` from the top of `telegram_webhook`
   is a 3-line free backup if the job queue ever stalls (webhook pushes
   are what keep the instance awake, so they're a natural liveness
   source).

### 7.2 Data fail-safety (should)

7. **Weekly self-backup to your chat** — the Sunday digest job also
   builds an in-memory zip (attendance CSV via `export_service`, vault
   ZIP via `logic/vault`, exams/calendar JSON) and sends it with
   `bot.send_document`. ~40 lines, all existing services, zero infra:
   your data never lives *only* in Neon. Best-effort, retried via the
   same queue.
8. **Boot-safe migrations** — already true (additive `alembic upgrade
   head` at boot); this slice adds no migration.

### 7.3 Observability & liveness (should → could)

9. **`/healthz` tells the truth** — extend it to return `queue_depth`,
   `cache_backend` (`upstash` | `memory`), `last_drain_unix`. One
   browser tab (or the UptimeRobot check) shows whether the fail-safe is
   actually armed.
10. **Structured retry log lines** — `retry queued chat=… attempt=…
    delay=…s` · `retry sent chat=…` · `retry exhausted chat=…` ·
    `retry dropped chat=… reason=Forbidden`. Render's log viewer is the
    dashboard; no Sentry needed at $0 (Sentry's free tier is a later
    option — `multi-user-plan §9` already notes it).
11. **Liveness heartbeat** — the Sunday digest doubles as a "bot is
    alive" signal; add `last_trigger_tick` to `/healthz` to confirm the
    5-min trigger job is running.

### 7.4 Known gaps — documented, not fixed (single-user scope)

| Gap | Status |
| --- | --- |
| `/api/*` has no auth (public `chat_id` param) | Documented MVP gap; `multi-user-plan §4.2` fixes it with tokens |
| No crash monitor beyond logs + UptimeRobot | Accepted at $0; Sentry free tier as later add-on |
| >4096-char messages (overlong digest) | Permanent `BadRequest` → dropped; the drop log line must be *loud* so it surfaces in review |

---

## 8. Open questions (decide at the whiteboard before coding)

| Item | Default position |
| --- | --- |
| At-least-once semantics: a nudge could in theory double-deliver if the first send succeeded but the response was lost | Accepted — small budgets (≤4), the `completion` dedupe contract keeps the *visible* surface correct; a rare duplicate nudge beats a lost one |
| Migrate all ~30 handler `reply_text` sites now or phase? | Phase — triggers first (the failure-sensitive core); replies second |
| Dead-letter: drop after 4 attempts vs keep retrying slowly | Drop + log — a message that fails 4× over ~7 min won't succeed at minute 30 either; the dead list is inspectable in the Upstash console |
| `upstash-redis` sync client + `to_thread` vs async client | Sync + `to_thread` — smaller surface, same latency for one REST call |

---

*Back to the top → [Lumina — Durable Send-Retry Queue + Redis Cache](#lumina--durable-send-retry-queue--redis-cache-slice-o)*
