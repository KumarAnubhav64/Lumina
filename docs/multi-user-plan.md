# Lumina — Multi-User Plan (Slice N)

> **Status: PLANNED — nothing below is implemented yet.**
> Working branch: `multi-user`. `master` stays frozen at the shipped
> single-user product (`cbc5290`) — no feature work touches it until a slice
> here is battle-tested.
>
> Companion docs: [`design.md`](../design.md) (philosophy) ·
> [`docs/tradeoffs.md`](tradeoffs.md) (constraints) ·
> [`docs/architecture.md`](architecture.md) (data flows).

---

## 0. Why & the non-negotiables

**Goal:** ship Lumina as a real product other people (ADHD students) can
register for and use — without touching master, without paying for infra,
and without breaking the deterministic core that makes it trustworthy.

The five invariants from `docs/tradeoffs.md §11` all still hold:

1. Total cost stays **$0** (every new service must have a free tier).
2. Numbers are **exact** — the LLM never computes.
3. The LLM **never writes** — writes go through the existing validated,
   deterministic paths only.
4. **Nudge discipline** holds *per user*: budget, time box, silent mode, dedupe.
5. Migrations stay **additive and boot-safe** (Render runs `alembic upgrade
   head` at every boot).

Plus two new ones for multi-user:

6. **Existing single-user data survives** — the owner's subjects, attendance,
   ideas, plans all backfill into the new tenancy on migration.
7. **Every request, trigger, and dedupe key is scoped to a user.** A user
   must never see, suppress, or collide with another user's state.

---

## 1. The honest capacity model (design for scarcity)

The free tier dictates how many users we can serve. Be honest about it now;
it shapes every decision below.

| Resource | Free-tier reality | Ceiling implication |
| --- | --- | --- |
| Render web service | 1 instance, ~512 MB, sleeps after ~15 idle min, ~30 s cold start | One process. Everything in-process is fine; everything cross-instance is not |
| **Groq API** | **~30 req/min, ~1k req/day — org-wide, shared by ALL users** | **The binding constraint.** The entire product must degrade gracefully when it's spent |
| Neon Postgres | 100 CU-hrs/mo, 0.5 GB storage, scale-to-zero after 5 min | Fine for a closed beta; storage forces us to keep memory caps (already in place) |
| Telegram | Free, no practical message cap | Not a constraint |

**Target: a closed beta of ~50–100 registered users**, gated by invite codes,
with per-user quotas and a **global LLM budget ledger** (see §6). The moment
demand outgrows Groq's free tier, the budget ledger is the thing that turns
into a paid tier — the design makes that a config change, not a rewrite.

---

## 2. The tenancy audit — what's scoped, what's not (the real finding)

The codebase is *half* tenant-scoped. This is the central finding:

| Domain | Table | Scoped today? |
| --- | --- | --- |
| Brain | `ideas` | ✅ `chat_id` |
| Bot memory | `conversation_messages` | ✅ `chat_id` |
| One-rule | `gap_plans` | ✅ `chat_id` + unique (chat, day, gap_start) |
| Academic root | `subjects` | ❌ **global** — and `code` is `unique` **globally** |
| Academic children | `timetable_slots`, `attendance_logs`, `exams`, `syllabus_entries` | ❌ global (scoped only via `subject_id`) |
| Calendar | `calendar_events` | ❌ global |
| Goals | `activity_goals` | ❌ **global** — and `name` is `unique` **globally** |
| Settings | `bot_state` (silent mode) | ❌ global (key-only) |
| Dedupe | `interaction_logs` | ❌ global (event_type, key) |

Three concrete bugs that multi-user makes real (today they're invisible
because there's one user):

1. **`subjects.code` unique globally** → user B literally cannot add subject
   `CS101` if user A has it.
2. **`activity_goals.name` unique globally** → two users can't both have
   "DSA".
3. **`interaction_logs` dedupe is global** → user A's attendance prompt for
   `CS101|09:55` suppresses user B's identical prompt. Cross-user silent
   suppression. Same for gap asks, reminders, risk alerts, digests.

**Tenancy rule:** put `user_id` on the **roots** (`subjects`, `activity_goals`,
`calendar_events`) and on the **machinery** (`bot_state`, `interaction_logs`).
Everything that already hangs off a subject (`timetable_slots`,
`attendance_logs`, `exams`, `syllabus_entries`) inherits tenancy through
`subjects.user_id` — no column, but every service query must join/filter
through the user's subjects.

---

## 3. Schema changes (one additive migration, N1)

```text
users           (id PK, telegram_id BIGINT UNIQUE, username, first_name,
                 timezone TEXT default 'Asia/Kolkata', status TEXT
                 [active|disabled], created_at)
invite_codes    (code TEXT PK, created_at, used_by_user_id FK NULL, used_at NULL)
subjects        + user_id BIGINT NOT NULL  — drop global unique(code),
                 add unique(user_id, code)
activity_goals  + user_id BIGINT NOT NULL  — drop global unique(name),
                 add unique(user_id, name)
calendar_events + user_id BIGINT NOT NULL
bot_state       + user_id BIGINT NOT NULL  (silent mode per user)
interaction_logs+ user_id BIGINT NOT NULL  (dedupe keys per user)
api_tokens      (id PK, user_id FK, token_hash, created_at, revoked_at)
```

**Backfill:** the current owner (from `ALLOWED_CHAT_IDS`, else a
`LUMINA_OWNER_TELEGRAM_ID` env var) gets the first `users` row, and their
existing rows get that `user_id`. Invite-code minting is owner-only for now.

> Note for the migration author: the two unique-constraint changes are the
> only *destructive-looking* bits. In Postgres, `DROP CONSTRAINT` +
> `ADD CONSTRAINT` in one migration is boot-safe because it's a no-op on
> fresh DBs and idempotent on re-run only if written with `IF EXISTS`
> guards — check how prior migrations handle this before writing it.

---

## 4. Onboarding & auth

### 4.1 The bot flow (invite-code closed beta — your choice)

```
/start (not registered)
  → "Welcome to Lumina 🌙 — your one-thing academic assistant.
     Enter your invite code to begin."
user: <CODE>
  → valid + unused? → create user → mark code used
  → "You're in! What timezone are you in?" (one-tap choices)
  → guided first steps: /timetable scan · /goal add · /idea
  → invalid/used? → gentle re-prompt; rate-limited attempts
```

- Owner is auto-registered on migration (no code needed).
- Owner-only **`/invite`** command (hidden — not part of the 11-command menu,
  registered like the other aliases) prints a fresh code. Codes are
  single-use.
- **Private chats only.** Group chats get "Lumina works in your private chat
  with me" — otherwise the trigger loop and per-user state get ambiguous.

### 4.2 The HTTP API (the second real leak)

Today the API trusts a `chat_id` query param with no auth. Multi-user fix:

- Every `/api/*` route requires `Authorization: Bearer <token>`; the token
  resolves to a user via `api_tokens`.
- Owner mints tokens (one per user at onboarding).
- `chat_id` param disappears from public routes — it's *derived* from the
  token, never client-supplied. (The demo/shot scripts get a token too.)

---

## 5. Caching — in-process TTL, swappable (your choice)

**`services/cache.py`** — a thread-safe TTL dict with a tiny interface:

```python
cache.get(namespace, key)   # namespaced by chat_id where relevant
cache.set(namespace, key, value, ttl_seconds)
cache.delete(namespace, key)
```

- Right for the free tier: one Render instance ⇒ in-process cache is correct
  and costs nothing. No network hop, no cold-start latency.
- **Swappable:** `cache.py` is the only import site. When we ever need
  shared state (2nd instance), Upstash/Momento drop in behind the same
  interface via an env var — no call-site changes.
- **What gets cached** (all deterministic, short TTL — safe, because a
  stale read is never *wrong*, just slightly old):
  | Data | TTL |
  | --- | --- |
  | Attendance risk report (per user) | 10 min |
  | `/recommend` situation snapshot | 5 min |
  | Today's plan (`plan_for_day`) | 1 min |
  | Idea folder tree | 1 min |
- **Invalidation:** writes invalidate the affected namespaces where cheap
  (risk report on attendance log); otherwise short TTLs are the safety net.
- Never cache user content — only computed derivatives.

---

## 6. Rate limiting & the LLM budget ledger (the centerpiece)

Two layers. The second one is what actually keeps us alive on Groq's free
tier.

### 6.1 Per-user rate limits (fairness)

- A token-bucket wrapper around command handlers: e.g. 10 commands/min per
  user; LLM-bearing commands (`/ask`, `/inspire`) stricter (e.g. 3/min).
- Per-user daily quotas (stored, so restarts don't reset them):
  - Vision scans: **5/day** (the most expensive call — image tokens)
  - `/ask`: 30/day · `/inspire`: 10/day
- `/start` + invite-code attempts: 5/hour (anti-farming).
- Abuse response: quota-exceeded = polite message + deterministic fallback
  (never a crash), *not* a ban — unless a user trips the disabled-flag path.

### 6.2 The global LLM budget ledger (survival)

Groq's free tier (~30 RPM / ~1k req/day) is **org-wide** — one heavy user
can starve everyone. `services/budget.py` tracks every LLM call in a
rolling window (minute + day). When budget is low:

1. **Non-urgent LLM work is skipped first** (phrasing glosses, `/inspire`
   — all have deterministic template fallbacks already).
2. **`/ask` degrades** to the digest-style deterministic answer.
3. **Vision keeps priority** (functional: the user is mid-scan) — but a
   429 mid-scan gets the existing corrective-retry → friendly-fail path.

**Priority order when the ledger is near-empty:**
`vision (functional) > /ask > /recommend phrasing > /inspire > glosses`.

**429 handling** (all LLM paths): exponential backoff, one retry, then the
template fallback. This is already the vision pipeline's behavior — the
ledger just makes it global and anticipatory instead of reactive.

---

## 7. Triggers go per-user (and per-timezone)

Today the trigger loop iterates `settings.ALLOWED_CHAT_IDS` and sends the
*same* computed trigger set to the one chat. Multi-user version:

- Iterate **active registered users** (one query — the new `users` table
  replaces `ALLOWED_CHAT_IDS` as the gate).
- Every trigger query gains the user's scope:
  - `due_attendance_prompts` → filter slots through `subjects.user_id`
  - `due_gap_plan_asks` / `due_gap_plan_reminders` → already chat-scoped;
    ask/reminder dedupe keys become per-user via `interaction_logs.user_id`
  - `due_risk_alert` / `due_weekly_digest` → per-user
- **Nudge discipline per user:** each user's budget, silent mode, and 21:00
  cutoff evaluated in *their* timezone.

### Per-user timezone (real change)

`app/time.py` today returns one global wall clock from `settings.TIMEZONE`.
Multi-user needs `users.timezone`:

- `app/time` gains `local_now(tz_name)` — the existing `now()`/`today()`
  become the owner-default wrappers.
- Handlers resolve the user's tz from the DB once per update (cached in the
  per-user cache, TTL 10 min).
- Triggers compute each user's `now` separately. This is the subtle part —
  the trigger *functions* stay pure; the runner passes the user's clock in.

---

## 8. Agentic v1 — the no-drift version (answering "will we drift?")

**Short answer: tools + natural language is good — *if* the tools are the
deterministic core.** The rule that makes Lumina trustworthy stays exactly
as written in `design.md §17.4`:

> The AI thinks. The system decides. The LLM never computes and never writes.

"More agentic" here means the LLM moves from *phrasing one decision* to
*orchestrating a short sequence of decisions* — still over computed facts.

**The pattern (already proven by `/recommend` and `/ask why`):**

```
deterministic core (logic/ + services/)   →  computed facts
        ↓                                        ↑
   [tool calls]                    [validated structured output]
        ↓                                        ↑
     LLM (planner)  ─────────────────────────────┘
        ↓
   deterministic execution (only via existing validated paths)
```

### 8.1 What an agentic tool layer looks like here

- **Tools are read-only deterministic functions.** `get_risk_report()`,
  `get_today_plan()`, `get_gaps()`, `list_open_ideas()`, `list_goals()`,
  `get_exam_countdowns()` — every one returns facts computed by
  `logic/`/`services/`. The LLM can *call* them, never compute their output.
- **Structured output is validated against the facts.** If the planner
  proposes "do DSA 10:00–11:00", the system verifies that session is exactly
  one the scheduler computed — otherwise the proposal is rejected and the
  deterministic one stands. (Same principle as `logic/scan.py` parsing
  vision output: *the model can misread, it can never write.*)
- **No write tools in v1.** The LLM never mutates state. Writes continue
  through the existing validated, user-confirmed paths (`/scan` confirm,
  `/edit` validation, `/goal add`). If we ever add write tools, they go
  through a confirm step first — that's the "negotiation, not discipline"
  contract.

### 8.2 The two v1 deliverables (both fit the pattern)

1. **Morning daily plan** — `/today` assembles the day deterministically
   (classes → gaps → scheduled sessions → open ideas → risk) and the LLM
   phrases it: *"Your one focus today: DSA — you have a 10:00 gap and an
   exam in 6 days."* The facts are computed; only the sentence is LLM.
   Degrades to the existing deterministic status text with no key.
2. **Why-gloss on `/recommend`** — the deterministic ranking already picks
   the top commands; the LLM explains *why* in one line. Same
   `agents/recommender` pattern, no change to the ranking.

### 8.3 What we deliberately do NOT do (the drift guard)

| ❌ Drift trap | ✅ The rule |
| --- | --- |
| LLM answers "what's my attendance?" from memory | Numbers always come from `logic/` — LLM quotes, never recalls |
| LLM schedules sessions itself | Sessions come from the scheduler; LLM only selects/phrases |
| LLM writes to the DB directly | No write tools; all writes validated + user-confirmed |
| Autonomous actions without confirmation | Proactive = nudge + ask, never act |

---

## 9. Ops & observability

- **Per-user logging:** every log line carries `user_id` (structured `key=value`
  prints — the free-tier-compatible equivalent of a logger, plus a thin
  `logging` wrapper where it earns its keep).
- **`/healthz` unchanged** (keep-alive contract, `docs/tradeoffs.md §7.1`).
- **Error surface:** keep the print-based error handler; add a
  `logging.error` with user context. Sentry's free tier is an option later,
  not a v1 dependency.
- **Deploy unchanged:** boot-time `alembic upgrade head` applies the N1
  migration; webhook keep-alive keeps the single instance awake.

---

## 10. Rollout slices (each independently shippable & testable)

| Slice | Delivers | Test gate |
| --- | --- | --- |
| **N1 — Tenancy** | `users` + `invite_codes` + `subjects.user_id` + `activity_goals.user_id` + `calendar_events.user_id` + `bot_state.user_id` + `interaction_logs.user_id` + unique-constraint fixes + backfill owner + private-chat gate + `/invite` + API tokens | Existing suite stays green; new tests: cross-user isolation (two users, same subject code & goal name), dedupe isolation, backfill idempotency |
| **N2 — Limits** | `cache.py` + token-bucket rate limiter + per-user quotas + `budget.py` ledger + degradation tests | Budget tests: ledger near-empty → fallback chosen; 429 → retry → fallback |
| **N3 — Per-user triggers & timezone** | Loop over `users`; per-user trigger scoping; `users.timezone` wall clocks | Trigger tests run with two users, two timezones; discipline counted per user |
| **N4 — Agentic v1** | Morning daily plan + `/recommend` why-gloss + structured-output validation guardrail | Planner validation tests: LLM proposes wrong session → rejected; no write-tool tests (there are none) |

Each slice lands on `multi-user`, gets its own deploy, is used by you for a
few days, and *only then* merges to master. Master's 648 green tests are the
floor, not the ceiling.

---

## 11. Open questions / risks

| Item | Position |
| --- | --- |
| Group chats | Rejected in v1 (private chat = one user = one identity). |
| Account deletion / data export | Owner can disable a user (flag). GDPR-lite `/delete-me` deferred — document it now so it's cheap later. |
| Storage ceiling 0.5 GB | Conversation memory already capped (100/chat); photos are `file_id`s (small). Ideas with photos are the biggest rows — fine at beta scale. |
| Neon "one project per user" trick | Rejected — 100-project ceiling and per-user migration tooling is overkill for a closed beta. One DB, row-level tenancy. Revisit only at real scale. |
| Second Render instance (SPOF) | Deferred. When it comes, `cache.py` swaps to Redis and the budget ledger moves to the DB. Both are pre-designed seams. |
| Groq paid tier later | The ledger + quotas are exactly the knobs a paid tier turns. |
| Owner timezone default | Existing `settings.TIMEZONE` becomes the owner's; migration backfills it. |

---

*Back to the top → [Lumina — Multi-User Plan (Slice N)](#lumina--multi-user-plan-slice-n)*
