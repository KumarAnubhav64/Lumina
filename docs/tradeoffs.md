# Lumina — Engineering Trade-offs & Optimizations

Every non-obvious decision in this codebase, and why. Read this when you are
about to "improve" something: it documents the constraints (free tier, nudge
discipline, deterministic core) that the current shape is optimising for, so
you can tell a real win from a regression.

Companion docs: [`design.md`](../design.md) (philosophy + roadmap) and
[`README.md`](../README.md) (practical guide).

## 0. The three ground rules everything trades against

1. **Free by design (§17.6).** Telegram + Groq free tier + Neon free tier +
   Render free tier. Total running cost is $0. Every design decision below is
   downstream of this.
2. **Deterministic core, AI at the edge (§11).** Math, scheduling, validation
   are pure Python with tests. The LLM only *phrases*. This buys trust and
   testability at the cost of "intelligence" — Lumina never guesses numbers.
3. **Nudge discipline (§17.3).** A muted bot is a dead bot. Proactive
   messaging is budgeted and time-boxed; attendance prompts are the one
   exception (functional, not proactive).

---

## 1. Architecture

### 1.1 One web service runs both the API and the bot
**Trade-off.** FastAPI and the Telegram bot share one Render web service;
the FastAPI lifespan boots the bot and registers the webhook when
`PUBLIC_WEBHOOK_URL` is set. Sharing one free instance keeps cost at $0 but
means a bot crash can't take the API down (it can't — the lifespan catches
and degrades to botless) and vice-versa (a botless API is a smaller target).
The alternative (two services, or a separate worker) costs real money on
Render's free tier.

### 1.2 Webhook mode instead of polling (on Render)
**Optimization.** Telegram webhook = *inbound* traffic. Render's free
instance sleeps after ~15 min with no inbound traffic; every pushed update
wakes it. Polling is *outbound* and would let the instance sleep, killing the
15-minute trigger loop. The trade-off: webhook + polling both claim the same
bot token, so switching back to local polling requires
`delete_webhook()` (documented in the README) — the two modes fight.

### 1.3 The 15-minute trigger loop instead of a cron
**Trade-off.** Free Render has no cron service, so proactive behaviour is a
`job_queue.run_repeating(..., interval=300)` loop with **time windows**
(risk alert 08:00–09:00, weekly digest 19:00–19:05) and **one-shot
deduplication** via the `interaction_logs` unique key. Consequences:
- Triggers can fire up to 5 minutes late — fine for nudges, wrong for
  anything second-exact.
- A digest scheduled for "19:00" fires the first loop tick inside the
  window; if the instance slept through the window, it simply never fires
  that week. Accepted: a missed recap beats a nagging bot.
- The same loop is what the UptimeRobot keep-alive keeps running — the
  monitor is load-bearing, not decorative.
- **Timezones.** Containers run in UTC regardless of region, so every
  user-facing clock goes through `app/time.py`, which returns *naive*
  wall-clock datetimes in `TIMEZONE` (default `Asia/Kolkata`). Naive
  everywhere keeps `datetime.combine` comparisons and test injection
  simple; the trade-off is that a user in another zone must set `TIMEZONE`
  rather than having a per-chat clock (single-user MVP). `tzdata` is
  pinned so `zoneinfo` works on Render's slim image, and `render.yaml`
  ships `TIMEZONE: Asia/Kolkata` so the blueprint deploys correctly by
  default.

### 1.4 Single-user MVP (`ALLOWED_CHAT_IDS`)
**Trade-off.** No user scoping on any table; the allowlist is the entire
auth model. This is one deployment for one person — adding `user_id`
columns everywhere later is the cost of the simplicity now.

### 1.5 Migrations at boot
**Optimization (and a constraint).** Render's free tier has no
`preDeployCommand`, so `startCommand` runs `alembic upgrade head && uvicorn`.
Migrations are written idempotently so every boot/restart is safe. The
trade-off: a bad migration bricks the deploy rather than blocking it before
start — which is why the migration set stays small and additive.

---

## 2. Persistence (Neon Postgres)

### 2.1 Exact rational arithmetic for attendance math
**Optimization over floats.** `logic/attendance.py` uses `Fraction` for
every comparison and `floor`/`ceil` of exact rationals, so bunk-allowance and
recovery counts are never off-by-one from floating-point rounding at e.g.
66.666…%. Cost: microseconds per call — irrelevant at single-user scale, but
this is exactly the kind of number a student *relies* on.

### 2.2 `CANCELLED`/`EXCUSED` are excluded from attendance
**Trade-off.** Only PRESENT + ABSENT count toward "held". A cancelled class
neither helps nor hurts — institutionally correct (the class never happened)
but it means a cancelled class doesn't relax your bunk budget either. The
alternative (count cancelled as present) inflates attendance and hides risk.

### 2.3 Unique constraints as idempotency
**Optimization.** `(subject_id, date)` on attendance, `(event_type, key)` on
interaction logs, `(subject_id, exam_date, label)` on exams,
`(event_date, title)` on calendar events. The bot never double-logs, never
double-nudges, never double-adds an event, even when the trigger loop
re-runs or a callback is tapped twice.

### 2.4 Conversation memory is capped (`KEEP_PER_CHAT = 100`)
**Trade-off.** `/ask` memory is real rows so the LLM can follow up. The
prune-on-insert cap keeps the table bounded on Neon's free storage. Cost:
conversations older than ~50 exchanges are forgotten — acceptable for a
personal assistant, wrong for a support bot.

### 2.5 SQLite in tests, Postgres in prod
**Trade-off.** Models use portable column types (no Postgres-only types), so
the 705 tests run against in-memory SQLite — fast and dependency-free. The
gap: SQLite doesn't enforce everything Postgres does, and connection
semantics differ, so the migration + a scratch-DB `upgrade head` check is
the guardrail (see the deploy flow).

---

## 3. The deterministic core

### 3.1 Greedy scheduling instead of optimal packing
**Trade-off.** `fit_activities` fills goals largest-first into the largest
between-class gap, spilling into the end-of-day window. Real gap-filling is
bin-packing (NP-hard-ish); greedy is deterministic, explainable, and *good
enough* — but can leave a small gap unused while a smaller goal could have
fit there. The doc explicitly accepts this: sessions shorter than
`MIN_SESSION_MINUTES` (10) are never created, and leftover minutes are
*reported, never invented* (§17.5).

### 3.2 Negotiation semantics (Slice I)
**Optimization + deliberate limits.**
- Full target first; if it can't fit, roll the window cursors back and try
  the **viable floor** (`/add DSA 4h min 1h`; default `max(15, minutes/4)`).
- Busy days (≥5 classes) scale every full target to 50% *before* fitting.
- A session below the floor is never created — a 30-min "DSA" when the floor
  is 60 is reported as unscheduled, not scheduled.
- Plans are computed on demand, so editing/scansing the timetable
  renegotiates automatically — no reconciliation job needed.
Trade-off: negotiation is *downward only*. Lumina scales effort down but
never invents time it doesn't have; a goal that can't meet even its floor is
honestly reported.

### 3.3 End-of-day window (last class → 22:00)
**Trade-off.** A 4h daily goal rarely fits between classes, so the evening
window is overflow. This can schedule "DSA 19:30–22:00" on a day you'd rather
rest — but without it, big goals would report unscheduled every single day
and the product would be useless. `day_end` is a single constant today;
per-goal time preferences are an open improvement.

### 3.4 Gap detection is exact to the microsecond, floored to minutes
**Optimization.** Time math uses integer microseconds (never float seconds),
so `09:55:30 → 10:00:00` gaps compute correctly. Durations floor to whole
minutes for display. Cost: a few hundred lines of careful helpers instead of
`datetime` arithmetic — the kind of thing that silently breaks on DST or
30-second timetables.

### 3.5 Day-scoped, week-templated timetable
**Trade-off.** `timetable_slots` stores a weekly pattern (weekday + time),
and a date is resolved to its weekday. One-time changes (a Monday lecture
moved to Tuesday *just this week*) are impossible without editing the
template. The calendar-event HOLIDAY model covers the common "no classes
today" case cheaply; exceptions to the pattern remain out of scope.

---

## 4. The vision pipeline (timetable + calendar photos)

The single most-tuned subsystem. Every knob below exists because of
**Groq free-tier token limits** and **real photo pathologies**.

### 4.1 Downscale ≤1024 px + re-encode to JPEG (quality 85)
**Optimization.** Huge phone photos starve the model's output budget — the
token allowance is shared between the image and the answer. Downscaling +
JPEG re-encode cuts image tokens dramatically. Trade-off: small/blurry text
can be lost, so the prompt tells the model to guess the most reasonable
value and the user *must* review the preview before Apply.

### 4.2 EXIF rotation applied before downscaling
**Fix, not a choice.** `thumbnail()` doesn't transpose; a portrait photo
would reach the model sideways. `ImageOps.exif_transpose` first, then
thumbnail — verified by a test that builds an EXIF-tagged image.

### 4.3 `reasoning_effort="none"` for qwen
**Optimization.** qwen3.6-27b's default thinking mode can burn the whole
output budget emitting `<think>` blocks before any JSON. Disabling reasoning
yields direct structured output (~3 s per scan). Fallback: models that
reject the kwarg get a plain call (`BadRequestError`/`TypeError` → retry
without it), and think-block stripping + the corrective retry still cover the
output. Trade-off: the model thinks less, so harder photos may need a retry.

### 4.4 `<think>`-block stripping
**Hardening.** Handles closed blocks *and* the dangling unclosed opener —
the exact pathology seen live where thinking ate the whole budget and the
block never closed. Cheap insurance against a model-version change.

### 4.5 One corrective retry, then fail
**Trade-off.** A non-JSON first answer gets exactly one corrective retry
("output only JSON"), then the user sees a friendly error. Unlimited retries
would burn free-tier rate limits and spam; zero retries would fail on the
common "the model wrapped prose around the JSON" case.

### 4.6 The model proposes, deterministic code decides
**Architectural rule (§11).** The vision output goes through a strict pure
parser (`logic/scan.py`, `logic/calendar_scan.py`) that normalizes days,
times (including bare 12-hour PM), lab markers (`"CS-3101 Lab1"` → code
stripped), dedupes, sorts, and rejects structural garbage. The model can
*misread*; it can never *write*. Cost: the parsers are conservative — a
weird-but-valid layout can be rejected rather than guessed.

### 4.7 Calendar-kind auto-classification
**Heuristic, deliberately imperfect.** Titles are classified HOLIDAY /
EXAM / OTHER by keywords plus a "… Day" suffix rule ("Independence Day",
"Sports Day" → holiday). It's wrong sometimes (a "Workshop Day" is
classified a holiday). Trade-off: zero-input convenience for text
ingestion vs. asking the user to tag every event; a wrong HOLIDAY only frees
time — it never fabricates obligations.

---

## 5. LLM at the edge (Groq)

### 5.1 Model choices
| Job | Model | Why |
| --- | --- | --- |
| Explain (`/why`) | llama-3.3-70b-versatile | Best reasoning-per-token on free tier |
| Vision (`/scan`, calendar) | qwen/qwen3.6-27b | Multimodal, direct structured output with `reasoning_effort=none` |
| (future nudges) | llama-3.1-8b-instant | Cheapest/fastest, unused so far |

### 5.2 `temperature=0` everywhere
**Optimization.** The LLM is a phraser, not a thinker — determinism of
phrasing matches the determinism of the numbers it quotes.

### 5.3 Template fallbacks on every LLM path
**Reliability.** Missing key, rate limit, network failure → deterministic
template answer, never a crash. This is what makes the free tier viable:
LLM flakiness is a UX downgrade, not an outage. Trade-off: the fallback
text is stiffer than the LLM's.

### 5.4 `/ask` is read-only by contract
**Trade-off.** The world-state renderer gives the LLM computed facts and
the system prompt refuses actions. Simpler and safer than tool-calling;
cost: `/ask` can't act on what it reasons about.

---

## 6. The bot

### 6.1 One-tap attendance logging
**Non-negotiable (§17.1).** Inline buttons on a post-class prompt beat any
free-text flow. The prompt fires only in a 10-minute window after a class
end, only if the class isn't logged yet, and is never gated by silent mode —
logging is the contract, not a nudge.

### 6.2 Proactive budget: 2/day, none after 21:00, silent mode
**Trade-off (discipline over helpfulness).** Gap nudges and the risk alert
share a daily budget of 2 interactions and die after 21:00. This
deliberately under-serves busy days — the alternative (always notify)
produces a muted bot, which is worse.

### 6.3 The weekly digest doesn't consume the daily budget
**Judgement call.** A Sunday recap is a different cadence; blocking it
because two nudges already fired today would be wrong. It *is* gated by
silent mode and its own once-per-Sunday dedupe.

### 6.4 Scan flows are in-memory
**Trade-off.** `/scan` and `/calendar scan` confirmation state lives in
process memory (`bot/scan_flow.py`, `bot/calendar_scan_flow.py`). A Render
restart silently expires a pending confirmation — which is safe (nothing is
written without Apply) and much simpler than a DB-backed state machine. The
cost: a user mid-flow during a deploy just re-runs the command.

### 6.5 `/edit` validates, doesn't just write
**Optimization.** Upsert checks subject existence, `start < end`, and
overlap against the *rest* of that weekday before writing, replacing the
slot at (day, start). The overlap check is what keeps the deterministic core
(which assumes non-overlapping slots, raising otherwise) from seeing
corrupt input.

### 6.6 Plain-text rendering — one HTML message, escaped to death
**Trade-off.** Telegram's `parse_mode` (HTML or MarkdownV2) is the only way
to get bold/code/columns in a chat — but it also *rejects* any message
containing malformed markup, and the usage strings are full of
`<day>`-style placeholders that HTML would swallow as tags. So Lumina
renders **plain text everywhere**, and the LLM outputs (`/ask`,
`/ask why`, `/inspire`, `/recommend`) are sanitized through
`bot/formatting.py::clean_agent_text` before sending: headings become
lines, `-` bullets become `•`, `**bold**`/backticks/links are stripped to
their text, while idea ids like `#5` and `#tags` survive. The agent
prompts request plain text too, so the sanitizer is a safety net (applied
on the bot *and* the `/api/*` surfaces). Percentages in reports, risk
alerts, syllabus, and the digest render as `█`/`░` bar charts.

The exceptions are **`/timetable`** and the **syllabus coverage** view
(`/academic syllabus` and the `/academic` overview): lightweight
header-rule `<pre>` tables sent with `parse_mode="HTML"` — the only place
real columns survive in a chat. Both share one builder
(`messages._aligned_table`) and are kept **narrow on purpose** (3-letter
days, capped columns, no per-row borders — ≈40 display cells total): a
wide `<pre>` table wraps on narrow phone screens and reads slower than
the plain list it replaced, so the compact shape is what keeps it fast to
read. Every cell is `html.escape`d — and in the `/academic` overview the
plain exam/calendar sections are escaped too, so the joined message stays
valid HTML. Padding is display-width-aware (emoji/CJK cost 2 cells,
variation selectors cost 0) so the 🧪 lab marker or 🟢 status dots can't
misalign the grid; over-long subjects truncate with `…`. Cost: two
special-cased messages — any future HTML message must follow the same
escape-everything rule.

### 6.7 Durable send-retry queue on Upstash instead of in-process retry
**Trade-off.** Render free sleeps after ~15 idle minutes — retry state held
in Python memory dies with the process. The trigger-loop sends go through
`bot/send.py::send_guarded`, which enqueues failed sends as JSON envelopes
in an Upstash serverless Redis sorted set (scored by next-due time) and a
drainer re-sends them with exponential backoff. Cost: an external service
to configure (two env vars, free tier 256 MB / 500K commands/mo — single-user
traffic is <1% of that) and the envelope/completion machinery. Benefit: the
product's core promise — the right nudge at the right minute — survives a
429, a network blip, or a cold start.

Deliberate bounds (why it stays cheap and safe):
- **One attempt schedule**: 30 s → 60 s → 2 m → 4 m, capped at 15 m; a 429's
  `RetryAfter` wins; 4 attempts then dead-letter + log. A message that
  fails 4× over ~7 min won't succeed at minute 30 either.
- **Permanent errors never queue** — `Forbidden`/`BadRequest` are dropped
  immediately; retrying them is spam forever.
- **Exactly-once *visible* semantics** — the `mark_*_sent` dedupe runs only
  on confirmed delivery (fresh or re-sent), never on enqueue, so retries
  can't double-nudge. At-least-once under the hood (a lost response could
  in theory double-deliver) is accepted — a rare duplicate beats a lost
  nudge.
- **Fail-safety is layered**: poison-pill guard, boot-time sweep, global
  circuit breaker (5 consecutive failures → 5-min pause), 500-envelope cap,
  7-day dead-letter TTL, and a webhook-push drain backup.
- **Graceful degradation** — unset env vars or an Upstash outage drop back
  to today's fire-and-forget behavior, logged once, never blocking a send.
- **Tests never touch the network** — everything runs against `MemoryRedis`
  (a dict-backed fake), so the 705-test suite stays hermetic.

---

## 7. Deployment & ops (Render free)

### 7.1 Keep-alive via UptimeRobot on `/healthz`
**Trade-off.** Inbound pings every 5 min keep the instance awake so the
trigger loop runs; this is an external dependency — if it dies, the bot goes
quiet (still reachable by direct messages, since those also wake it).
Alternative: no keep-alive, but then proactive nudges stop working — the
product's core promise.

### 7.2 Cold starts are accepted
The free instance sleeps after ~15 idle minutes and takes ~30 s to cold
start; the first message after a sleep is slow. Paid tiers remove this but
cost money; the keep-alive minimizes, not eliminates, sleep.

### 7.3 `pip install -r requirements.txt` (not `uv`) on Render
**Constraint.** Render's free runtime is plain Python; `requirements.txt` is
generated by `uv export --frozen` so the lockfile discipline still applies.
Trade-off: generated-file drift risk if someone edits `pyproject.toml`
without re-exporting.

### 7.4 Health endpoint doubles as the keep-alive target
`/healthz` is trivial (`{"status": "ok"}`) — deliberately no DB ping, so
UptimeRobot monitoring can't be tripped by Neon's occasional sleep-blip
under load. Trade-off: it won't catch a DB outage; a DB outage surfaces as
erroring handlers, which the bot logs.

---

## 8. API & export

### 8.1 CSV via the stdlib `csv` module
**Optimization.** Notes can contain commas and quotes; hand-rolled CSV would
produce a corrupt spreadsheet. `csv.writer` handles quoting and
line-terminators, at the cost of one small indirection (`logic/export.py`
stays pure, `services/export_service.py` loads rows).

### 8.2 Stateless `/api/ask` vs stateful bot `/ask`
**Trade-off.** The HTTP endpoint stores nothing; the bot persists
conversation memory. Same LLM, different memory policy — the API is for
scripts/tests, the bot is for humans.

### 8.3 One endpoint family per domain
**Consistency.** Every bot feature has a matching HTTP API (`/api/exams`,
`/api/syllabus`, `/api/calendar/events`, `/api/timetable/slots`,
`/api/attendance/export`, `/api/digest/weekly`). More surface to maintain,
but it makes the system scriptable and demoable — and each endpoint is a
thin wrapper over a tested service.

---

## 9. Testing

### 9.1 705 tests, pure logic tested directly
**Trade-off / optimization.** Pure functions get exhaustive edge-case tests
(scheduling, gap math, parsers); services get SQLite-backed integration
tests; the LLM is never called in tests (injectable fakes for both the Groq
client and the LangChain models). The bot's message formatting is tested as
pure text. Cost: DB/LLM/Telegram glue is only exercised manually on deploy.

### 9.2 Injectable clocks and clients
Every "today/now" and every external call (vision model, LLM) is
injectable — the suite is deterministic even though the product is
time-aware and model-dependent. Trade-off: test-only parameters in public
signatures (e.g. `today: date | None = None`).

### 9.3 The migration is checked, not assumed
Deploy runs `alembic upgrade head` at boot; the local check
(`DATABASE_URL=sqlite:///… alembic upgrade head`) plus the boot-time
idempotency catches schema drift before it reaches users.

### 9.4 CI enforces the numbers the README quotes
GitHub Actions runs the suite on every push with a `--cov-fail-under=80`
gate, so "705 tests · 86% coverage" is a claim the repo must re-earn — the
CI badge is live, the number is enforced, not asserted.

---

## 10. Deliberately not done (honest scope)

| Thing | Why not |
| --- | --- |
| Multi-user support | Single-user MVP; would need user scoping on every table |
| ICS/`.ics` calendar import | Text + photo ingestion covers the real "academic calendar" case; one more dependency |
| Optimal scheduling | Greedy is deterministic and explainable; optimal packing adds complexity for marginal gaps |
| Energy-aware goal selection | No reliable energy signal; floors + busy-day scaling capture the value |
| Streaks / motivation features | §17.5 — Lumina is a logistics optimizer, not a motivation engine |
| MCP servers, local LLMs, multi-agent, offline mode | §4 Layer-2 goals; defer until the deterministic core earns it |
| Web dashboard | Future; the Telegram surface + HTTP API cover today's needs |

---

## 11. If you change something, re-check these invariants

1. Total cost stays **$0** (any new service must have a free tier).
2. Numbers are **exact** (Fraction, integer time math) — no float drift.
3. The LLM **never computes or writes**; it only phrases computed facts.
4. **Nudge discipline** holds: budget, time box, silent mode, dedupe.
5. Nothing is **invented**: unscheduled minutes are reported, not created.
6. Migrations stay **additive and boot-safe**.
7. Free-tier **token budgets** still fit the vision pipeline (downscale +
   `reasoning_effort=none` + one corrective retry).
8. Every new pure function has a **test**; every new trigger has a dedupe key.
