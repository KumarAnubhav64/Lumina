# Lumina — Agentic Academic OS

> **A personal project.** An agentic system that observes academic schedules,
> reasons about constraints (attendance, time, energy), and acts proactively
> to protect both institutional requirements and personal goals.
>
> **Lumina is not a chatbot** — it's a task-oriented agent that notices
> opportunity and risk *before you do*.

**How to read this repo** — [`README.md`](README.md) is the practical, current
guide · [`docs/architecture.md`](docs/architecture.md) has the diagrams and
data flows · [`docs/tradeoffs.md`](docs/tradeoffs.md) documents every
engineering trade-off.

---

## Contents

1. [Why Lumina exists](#1-why-lumina-exists)
2. [What this project is (and is not)](#2-what-this-project-is-and-is-not)
3. [Core design philosophy](#3-core-design-philosophy)
4. [Project scope strategy](#4-project-scope-strategy)
5. [Current status](#5-current-status)
6. [High-level architecture](#6-high-level-architecture)
7. [Core system domains (world model)](#7-core-system-domains-world-model)
8. [The agent model](#8-the-agent-model)
9. [College MVP feature set (refined)](#9-college-mvp-feature-set-refined)
10. [Smart gap-filler (MVP centerpiece)](#10-smart-gap-filler-mvp-centerpiece)
11. [Role of LangChain](#11-role-of-langchain)
12. [Technology stack (evolving)](#12-technology-stack-evolving)
13. [Development order (important)](#13-development-order-important)
14. [How to work on this project](#14-how-to-work-on-this-project)
15. [Definition of success (personal)](#15-definition-of-success-personal)
16. [Final note to future you](#16-final-note-to-future-you)
17. [Product principles (non-negotiables)](#17-product-principles-non-negotiables)

---

## 1. Why Lumina exists

College life forces students to juggle:

| Constraint | Example |
| --- | --- |
| 🗓️ **Rigid timetables** | classes you can't move |
| 📊 **Attendance constraints** | e.g. 75% required |
| 📚 **Syllabus coverage** | topics that must be finished |
| 🎯 **Personal goals** | DSA, languages, skills |

Existing tools are **passive** (to-do lists, calendars), **manual** (constant
planning), and **non-negotiating** (fixed reminders).

> Lumina exists to **negotiate time on the user's behalf**.
>
> Lumina is not a chatbot. Lumina is a system that **notices opportunity and
> risk before the user does**.

---

## 2. What this project is (and is not)

| ✅ Lumina **IS** | ❌ Lumina **IS NOT** |
| --- | --- |
| A task-oriented AI agent | A generic chat interface |
| A stateful system with memory | A habit streak tracker |
| A proactive assistant | A motivation app |
| A long-term personal project | An LLM wrapper |

---

## 3. Core design philosophy

### 3.1 Agent first, not chat first

Agents emerge from **state → rules → triggers → reasoning** — not from
free-form conversation.

### 3.2 Deterministic core, AI at the edge

| Layer | Responsibility |
| --- | --- |
| ⚙️ **Deterministic** | scheduling, math, gap detection → pure Python |
| 🧠 **AI** | reasoning, explanation, negotiation → LLM via LangChain |

> **The AI thinks. The system decides.**

### 3.3 Proactive > reactive

Lumina should **initiate** nudges, **warn** about risks, **suggest** actions.
*Silence is a signal.*

### 3.4 Negotiation over discipline

Missed goals are not failures. They trigger **renegotiation, not punishment**.

---

## 4. Project scope strategy

This project has two layers:

| Layer | Scope |
| --- | --- |
| 🏫 **Layer 1 — College MVP** (time-boxed) | finishable in ~1–1.5 months · defensible in viva · demo-ready |
| 🌱 **Layer 2 — Personal Lumina** (long-term) | habit negotiation · smart gap-filling · deeper autonomy · MCP integration later |

> The MVP is a slice of the full system, not a separate project.

---

## 5. Current status

Everything is shipped, deployed, and green — **705 tests, 86% coverage**, enforced by CI on every push.

| Slice | What it delivered | Status |
| --- | --- | --- |
| — | uv environment · data models · Alembic migrations on Neon Postgres | ✅ |
| **A** | Deterministic attendance math — bunk allowance, recovery, risk tiers | ✅ |
| **B** | Deterministic free-gap detection | ✅ |
| **C** | Services layer · seed script · demo CLI · FastAPI endpoints | ✅ |
| **D** | Telegram bot — 1-tap attendance logging, proactive alerts | ✅ |
| **E** | LangChain + Groq agent — explains options, never decides | ✅ |
| **F** | Timetable from photo — `/scan`, vision extraction → confirm → DB | ✅ |
| **G** | Read-only `/ask` — conversational Q&A over computed facts, with memory | ✅ |
| **H** | Daily activity goals — deterministically scheduled into free gaps | ✅ |
| **I** | Habit negotiation — floors, busy-day scaling, auto-renegotiation | ✅ |
| **J** | Exams · syllabus coverage · calendar (text + photo) · `/edit` · digest · export | ✅ |
| **K** | **Brain** — ADHD idea inbox: command-gated capture (`/idea <text>`, `/idea photo` — never automatic), one-tap view/edit/done/delete, **Obsidian-style nested folders** (`/idea folder <id> <path>`, tree-first `/idea tree`, `logic/folders` deterministic normalization) + `#hashtag` grouping (`/idea tree <#tag>`, `/idea tag`), `/idea docs` markdown plan export (grouped by folder), **`/idea vault` Obsidian vault ZIP** (one `.md` per idea at its folder path, frontmatter, wiki-links), `/inspire` brainstorm (chunk by tag, tiny steps, topic ideas), **`/recommend` agentic command picker** (`logic/recommend` deterministic rule engine over a `services/recommend_service` situation snapshot; LLM phrases the top picks with a template fallback) | ✅ |
| **L** | **11-command surface** — consolidate 23 flat commands into umbrella commands (`/today`, `/goal`, `/timetable`, `/academic`, `/idea` tree/docs/vault, `/ask why`); old names stay as **hidden aliases** (`bot/commands.py` `ALIASES`, drift-guard-tested); Telegram `/` menu shows only the 11; `/recommend` suggestions use the new names | ✅ |
| **M** | **The one rule** — per-gap self-stated plans (`gap_plans`): the bot asks what *you* will do in each free gap, stores your words, and quotes them back in a ~15-min-left reminder. The ask is a functional question (not budgeted); the reminder is the budgeted nudge. Self-generated plans beat suggestions (§10, §17.3) | ✅ |
| **N** | **ADHD-first formatting** — the chat reads clean (`bot/formatting.py`): LLM outputs sanitized through `clean_agent_text` (headings → lines, `-` → `•`, `**`/backticks/links stripped, `#5` idea ids and `#tags` kept), percentages render as `█`/`░` bar charts (reports, risk, syllabus, digest), and `/timetable` is the *one* message rendered as an aligned monospace `<pre>` table (`parse_mode=HTML` — every cell and the usage hint escaped, emoji-width-aware padding so the 🧪 never misaligns a column, long subjects truncated with `…`). See `docs/tradeoffs.md` §6.6 | ✅ |
| **O** | **Fail-safe messaging** — `services/retry_queue.py` (durable send-retry on Upstash serverless Redis: envelope JSON in a sorted set scored by next-due, backoff 30s→4m capped at 15m with 429 `RetryAfter` override, 4 attempts → 7-day dead-letter, poison-pill guard, 5-failure circuit breaker, 500-envelope cap) + `services/redis_backend.py` (one injected `RedisLike` interface: `UpstashRedis` in prod, `MemoryRedis` for tests/local — tests never touch the network) + `bot/send.py::send_guarded` (the trigger loops' only send path: transient TelegramError → enqueue; `Forbidden`/`BadRequest` → drop + log; the `mark_*_sent` dedupe completion runs only on confirmed delivery, fresh or re-sent, so retries can't double-nudge) + `services/cache.py` (the `multi-user-plan §5` TTL cache seam — **in-memory by default**: a thread-safe `MemoryCache` TTL dict, so a bare `Cache()` actually caches; namespaced `lumina:cache:<ns>:<key>`; an optional `Cache(backend=get_redis())` Redis variant exists for the future multi-instance slice). Drainer runs on the 20-s job queue + a boot-time sweep after webhook registration + a free backup on every webhook push; `/healthz` reports `queue_depth`/`queue_backend`/`cache_backend`/`last_drain_unix`/`last_trigger_unix`. See `docs/redis-retry-plan.md` | ✅ |
| — | Deployment — Render free blueprint, webhook mode, keep-alive | ✅ |
| — | Timezone — every user-facing clock in the `TIMEZONE` wall clock (default `Asia/Kolkata`) | ✅ |

The deterministic core is **complete and demoable** — no LLM required for
anything above.

> **This is intentional.** We build foundation → world model → intelligence →
> agent — *not the other way around*.

---

## 6. High-level architecture

```mermaid
flowchart TB
    YOU(["You"])
    TG["Telegram chat"]
    SYS["Lumina — deterministic core<br/>services + logic"]
    DB[("Neon Postgres<br/>state")]
    AG["Agent reasoning<br/>LangChain + Groq"]

    YOU --> TG
    TG -->|"command / trigger / photo"| SYS
    SYS -->|"reads & writes state"| DB
    SYS -->|"computed facts"| AG
    AG -->|"reasoned options + explanations"| SYS
    SYS -->|"decision · message · log"| TG
```

**Key rule:**

> **LangChain never talks directly to the database.**
>
> Decision authority belongs to deterministic logic. Logic computes the
> viable options and constraints first. The agent reasons over these options
> (e.g. *"which option is better for the user?"*). The system executes the
> final chosen path.

---

## 7. Core system domains (world model)

Lumina reasons over four types of state.

| Domain | State it tracks |
| --- | --- |
| 🎓 **7.1 Academic** | subjects · timetable · attendance records · attendance thresholds · syllabus metadata |
| ⏰ **7.2 Temporal** | current time · next class · free gaps between classes · daily rhythm |
| 🎯 **7.3 Personal goals** (Phase 2) | goals (Japanese, DSA) · preferred effort · minimum viable effort · energy tags |
| 💬 **7.4 Interaction** | last suggestion made · user response (done / skip / silent) · recent patterns |

---

## 8. The agent model

Lumina is a task-oriented agent, not an open-ended chat agent.

```mermaid
flowchart LR
    O["👁️ Observe"] --> R["🧠 Reason"] --> A["⚡ Act"] --> L["📝 Log"] --> O
```

**What the agent does**

- ✅ decides whether an action is needed
- ✅ chooses which action
- ✅ explains why

**What the agent does NOT do**

- ❌ calculate attendance math
- ❌ query the database
- ❌ manage schedules directly

> **Those stay deterministic.** The flow is:
>
> *Logic computes options + constraints → Agent reasons/explains → System
> executes action.*

---

## 9. College MVP feature set (refined)

**Implemented in the MVP**

- 🖼️ Timetable ingestion (image → structured schedule, via Groq vision)
- 📅 Calendar stored in DB
- 🕹️ Attendance logging (1-tap Telegram inline buttons — make-or-break flow, see [§17.1](#171-one-tap-data-entry))
- ⚠️ Attendance risk prediction (recovery-cliff insight is the centerpiece, see [§17.2](#172-recovery-cliff-centerpiece))
- 🧩 Smart gap-filler (MVP: gap detection + nudge — the differentiator, see [§10](#10-smart-gap-filler-mvp-centerpiece))
- 🧭 "Should I attend?" reasoning agent
- 🔔 Proactive Telegram alerts (nudge-disciplined, see [§17.3](#173-nudge-discipline))
- 📧 (Optional) email draft generation

**Explicitly out of scope (for now)**

- full habit orchestration
- streak systems
- MCP servers
- local LLMs
- offline mode

> These remain architectural goals, not blockers.

---

## 10. Smart gap-filler (MVP centerpiece)

**Positioning — this is the differentiator.** No existing product bridges
attendance → study gaps. Attendance trackers (RollCall, Bunk It) know when
you're free but don't suggest what to do; AI schedulers (Motion, Reclaim)
aren't attendance-aware and cost $20+/mo. **Lumina closes that gap for free.**

| Instead of… | Lumina does… |
| --- | --- |
| *"Study Japanese at 5 PM"* | *"You have a 50-minute gap before DBMS. Want to do Japanese now?"* |

**MVP version (only this is needed)**

- detect idle gaps ≥ 30 minutes between classes
- nudge once per gap, with one suggested goal (seeded: DSA, Japanese, revision)
- 1-tap response (do / skip) — no chat required
- **Slice H upgrade** — the user's own daily goals (e.g. `/add DSA 4h`) are
  deterministically scheduled into the free gaps (largest gap first,
  end-of-day overflow) and the nudge names the actual session — *"DSA — 1h"*
  — not a guess.

**Phase 2**

- assign goals based on energy & time
- renegotiate when schedules change
- scale effort down when busy

> **This is not a habit tracker.**

---

## 11. Role of LangChain

LangChain is used deliberately and minimally.

| ✅ Used for | ❌ NOT used for |
| --- | --- |
| decision reasoning | database access |
| natural language explanation | scheduling logic |
| negotiation phrasing | control flow |

> **LangChain thinks. Python executes.**

**LLM provider — Groq.** Inference runs on Groq (LPU hardware, fast enough
for proactive nudges; free tier sufficient for MVP). Integration:
`langchain-groq` (`ChatGroq`).

| Model | Role |
| --- | --- |
| `llama-3.3-70b-versatile` | "Should I attend?" reasoning + negotiation phrasing (temperature 0) |
| `llama-3.1-8b-instant` | cheap proactive nudges / alerts |
| `qwen/qwen3.6-27b` (vision) | timetable photo → structured schedule (live-verified, Slice F) |

Auth: `GROQ_API_KEY` in `.env`.

---

## 12. Technology stack (evolving)

**Current**

| Layer | Choice |
| --- | --- |
| Language | Python |
| Environment & deps | uv |
| API | FastAPI |
| Messaging | Telegram Bot API |
| Storage | SQL (Neon Postgres) |
| Agent framework | LangChain + `langchain-groq` |
| Inference | Groq API (see [§11](#11-role-of-langchain)) |

**Future (optional)** — MCP · local SLMs · web dashboard · multi-agent
coordination

---

## 13. Development order (important)

> **This project must be built in this order** — skipping steps leads to fake
> agents.

1. ✅ **Infrastructure** — uv
2. ✅ **Data models** — timetable, attendance
3. ✅ **Slice A** — attendance math: pure functions + tests (percentage, bunk allowance, recovery, risk tiers)
4. ✅ **Slice B** — gap detection: pure functions + tests
5. ✅ **Slice C** — services layer + FastAPI risk/gaps endpoints + seed script (first demoable slice)
6. ✅ **Slice D** — Telegram bot: 1-tap attendance logging + nudge-disciplined proactive alerts
7. ✅ **Slice E** — LangChain + Groq agent: explains options, never decides
8. ✅ **Slice F** — timetable ingestion from photo: vision extraction (`qwen/qwen3.6-27b`) → pure parser validates → inline-button confirmation → deterministic DB write
9. ✅ **Slice G** — read-only `/ask` assistant: conversation memory (`conversation_messages`), world-state rendering, deterministic digest fallback
10. ✅ **Deployment** — bot + API on Render free tier: FastAPI lifespan starts the bot in webhook mode, `/healthz` keep-alive via UptimeRobot; Neon + Groq stay managed ($0 total)
11. ✅ **Slice H** — daily activity goals: `/add <name> <duration>` → deterministic scheduling into free gaps (between-class gaps first, end-of-day overflow), `/activities` plan, gap nudge suggests the scheduled activity
12. ✅ **Slice I** — habit negotiation (Phase 2 §10, deterministic): minimum-viable-effort floors (`/add DSA 4h min 1h`), busy-day scaling (≥5 classes → 50%), negotiation down to the floor before reporting unscheduled; plans are computed on demand so any timetable change renegotiates
13. ✅ **Slice J** — academic operations: exams (`/exam add <subject> <date> [label]`) with countdown + classes-left-before-exam, syllabus coverage (`/syllabus <subject> <covered>/<total>`) folded into the risk picture, academic calendar ingestion (text + photo→vision→confirm), manual `/edit` of single timetable slots (upsert/del/clear), weekly digest (Sunday 19:00, once per week), CSV export (`/export` + API)
14. ✅ **Slice K** — **Brain** (ADHD pivot): **command-gated** capture (`/idea <text>`, `/idea photo` — unhandled messages/photos are ignored, never auto-saved; photos stored by Telegram file_id), one-tap view/edit/done/delete buttons, **Obsidian-style nested folders** — `/idea folder <id> <path>` files an idea (no path = Inbox), `/idea tree` shows a folder tree (falling back to the flat inbox list while nothing is filed), `/idea tree <folder>` opens one folder (multi-word paths join), pure path normalization in `logic/folders.py` (deterministic, lowercase, slash-collapsing, `build_tree` rolls subtree counts up) — plus `#hashtag` tags auto-extracted from text (`logic/tags`) with manual `/idea tag` override (tags merge, never wiped, on content edits), `/idea tree <#tag>` filtering and `/inspire <#tag>` chunking by tag, `/idea docs` compiles all ideas into a markdown plan document (`brain_plan.md`, grouped by folder: Inbox first, then alphabetically), `/inspire` (5-minute next steps + topic brainstorm; deterministic scaffold without `GROQ_API_KEY`), open-idea count in `/today` — resurfacing stays on-demand only (nudge discipline); **`/idea vault`** exports the whole brain as an **Obsidian vault** (`logic/vault.py`, deterministic): a `brain_vault.zip` with a README home note + one `.md` per idea at its folder path, Obsidian YAML frontmatter (`id`/`status`/`tags`/`created`/`folder`), and `[[wiki-links]]` to related ideas (shared tag or folder) so the graph view has edges — `normalize_folder` also drops `.`/`..` path segments so vault paths can never escape the ZIP; also `GET /api/ideas/vault`; **`/recommend`** — an agentic command picker: `services/recommend_service.build_situation` packs the computed facts (risk tiers, current gap, exams ≤7d, open/unfiled ideas, goals that didn't fit, syllabus coverage for exam subjects, calendar today, silent mode, timetable presence) into a pure `Situation`, `logic/recommend.recommend` ranks the best commands deterministically (attendance risk / missing timetable first, live gaps and exams next, idea care low-pressure, `/today` as the always-present floor), the LLM (`agents/recommender`) phrases the top picks or a deterministic template without a key — recommends only, never acts (§17.4), on-demand only (§17.3); `/today` ends with a hint; also `GET /api/recommend`
15. ✅ **Slice L** — **command-surface consolidation** (ADHD-first: 23 flat commands is decision paralysis): the advertised surface shrinks to **11 umbrella commands** — `/today` (status·report·digest·export), `/goal` (list·add·remove), `/timetable` (view·scan·edit), `/academic` (exam·calendar·syllabus), `/idea` (save·view·tree·docs·vault), `/inspire`, `/ask` (+`why <subject>` → the old `/why` explainer), `/recommend`, `/silent`, `/cancel`, `/start`. Each umbrella dispatches to the **same handler** the old flat command used (`bot/handlers.py` — behavior identical); the old names stay registered as hidden aliases (`bot/commands.py` `ALIASES`, enforced by the drift-guard test: every registered handler is either in the menu or a documented alias). `/recommend` suggestions and every usage text now speak the new names
16. ✅ **Slice M** — the **one rule** (per-gap plans, the research-backed nudge upgrade): a `gap_plans` table (`models/bot.GapPlan`, migration `0f2a1c3e5b7d`) + `services/gap_plan_service` (upsert per (chat, day, gap_start), stale-day cleanup, `reminded` flag) + `bot/gap_plan_flow` (in-memory pending-ask state). `bot/triggers.py` replaces the suggestion nudge (`due_gap_nudges`) with **`due_gap_plan_asks`** — a functional question at gap start (silent/21:00 gated, *not* budgeted, deduped via the `gap_plan_ask` event) that asks the user for THEIR plan, carrying the scheduled activity only as a `hint` — and **`due_gap_plan_reminders`** — quotes the user's own plan back when ≤15 min remain (budgeted via the `gap_nudge` marker + the `reminded` flag). `handle_text` captures the reply only when an ask is armed (rejecting stale/ended gaps); a `gapask:…:SKIP` callback dismisses the ask. Self-generated if-then plans are the strongest evidence-backed nudge upgrade (Gollwitzer & Sheeran, 2006, d = 0.65 — docs/adhd-research.md)
17. ✅ **Slice N** — **ADHD-first formatting**: `bot/formatting.py` (`clean_agent_text` strips markdown the LLM leaks — headings become plain lines, `-`/`*` bullets become `•`, `**bold**`/`__bold__`/`*italics*`/backticks/`[links](url)` reduce to their text, `> quotes` keep their text, while `#5` idea ids and `#tags` are preserved because they're not headings; word-internal `*`/`_` like `recovery_if_skip_next` survive; deterministic + idempotent, applied on both the bot (`bot/handlers.py`) and the `/api/*` surfaces; the four agent prompts (`agents/explainer|assistant|inspire|recommender`) also request plain text so the sanitizer is a safety net). `bar()` renders percentages as one-glance `█`/`░` charts in the attendance report, risk alert, syllabus list, and weekly digest. `/timetable` and the syllabus coverage view are the only `parse_mode=HTML` messages: `messages.py` builds compact header-rule `<pre>` tables through one shared `_aligned_table(headers, rows, caps)` (timetable: 3-letter days, subject capped at 14 cells; syllabus: Subject|Done|Total|Pct|Status with 🟢/🟡/🔴 status dots — both ≈40 display cells so they render unwrapped on a phone; display-width-aware padding via `_disp_width` — emoji/CJK cost 2 cells, variation selectors cost 0; `html.escape` on every cell, on the timetable's usage hint via `timetable_view_text`, and on the `/academic` overview's plain exam/calendar sections) so real columns survive in Telegram chat and nothing can break the markup
18. ✅ **Slice O** — **fail-safe messaging** (docs/redis-retry-plan.md): `services/redis_backend.py` — one injected `RedisLike` interface (`get/set/delete/zadd/zrangebyscore/zrem/zcard/rpush/expire`) with an `UpstashRedis` (sync REST client, wrapped in `asyncio.to_thread`) and a thread-safe `MemoryRedis` (TTL-aware, injectable clock); `get_redis()` picks Upstash when `UPSTASH_REDIS_REST_URL`+`TOKEN` are set, else memory, degraded-logged once. `services/retry_queue.py` — `is_retryable()` (transient Telegram errors yes; `Forbidden`/`BadRequest` no), `backoff_delay()` (30·2^(n-1) capped at `RETRY_MAX_DELAY`), `enqueue()` (zadd envelope JSON scored by next_due_unix, 500-cap), `drain_due()` (zrem-before-send lease → send → on success `complete(payload)`; on retryable failure re-add with attempts+1 and 429 `RetryAfter` override; on exhausted/permanent → dead-letter with 7-day TTL; corrupt envelopes removed, breaker opens after 5 consecutive failures for 5 min). `bot/send.py` — `send_guarded(context, chat_id, text=…, reply_markup=…, parse_mode=…, completion=…)` returns sent/queued/dropped and only runs `run_completion` (dispatches to `mark_prompt_sent`/`mark_plan_ask_sent`/`mark_plan_reminded`/`mark_alert_sent`/`mark_digest_sent`, re-arming `gap_plan_flow.begin` for asks) on confirmed success. `bot/main.py` — all 5 trigger loops send via `send_guarded` with JSON-safe completion payloads; `drain_retry_queue` job every `RETRY_POLL_SECONDS`, boot-time sweep in `start_webhook`, and a webhook-push backup drain in `app/main.py`; `error_handler` now logs chat/update ids. `services/cache.py` — async namespaced get/set/delete over the same backend. `/healthz` returns `queue_depth`/`cache_backend`/`last_drain_unix`/`last_trigger_unix`. 29 new tests (classifier table, backoff math incl. cap + RetryAfter override, enqueue→drain round-trip, dead-letter + TTL, poison pill, breaker, queue cap, markup round-trip, cache TTL/namespaces/JSON, send_guarded success/transient/permanent, drainer re-sends and marks exactly once) — all against `MemoryRedis`, zero network
19. 🚧 **Cache users + habit orchestration** (later) — wire `risk_report`/`/recommend`/`plan_for_day`/`folder_summary` into `services/cache.py`; energy-aware goal selection beyond floors, multi-user

---

## 14. How to work on this project

- 🐢 **Build slowly**
- 🔁 **Commit often**
- ✨ **Prefer clarity over cleverness**
- 🔍 **Never let AI logic hide system behavior**
- 📖 **Read `docs/tradeoffs.md` before changing anything** — it documents every
  constraint the current code optimizes for (free tier, token budgets, nudge
  discipline, exact math, deterministic-first). A change that violates one of
  those invariants is a regression even if it "works".

> This is a thinking system, not a demo.

---

## 15. Definition of success (personal)

Lumina is successful when:

- ✅ you don't plan manually
- ✅ you don't accidentally cross attendance limits
- ✅ you study during gaps without thinking

> **Lumina fades into the background.** The best version of Lumina is invisible.

---

## 16. Final note to future you

> If you come back here feeling **overwhelmed**, **tempted to rewrite
> everything**, **unsure why this exists** — remember:
>
> you are learning **how real AI systems are designed**
>
> not how to call APIs
>
> not how to prompt LLMs
>
> **This skill compounds.**

---

## 17. Product principles (non-negotiables)

> Designed in from the start, not patched on later.

### 17.1 One-tap data entry

Attendance logging must take **under 3 seconds**: Telegram inline buttons
(✅ present / ❌ absent / ↪ cancelled) on a post-class reminder.
**If logging is slower than a dedicated app, Lumina loses.**

### 17.2 Recovery-cliff centerpiece

The hero insight is the **recovery cliff**: *"Skip one more class and you'll
need 6 straight classes to recover."* It is the screenshot-able, demo-able
hook. Everything else is supporting detail.

### 17.3 Nudge discipline

- max 1–2 proactive messages per day
- never nudge during class time
- never nudge after 21:00
- silent mode (no nudges until asked)

> **A muted bot is a dead bot.**

### 17.4 Deterministic-first explanations

The LLM (Groq) explains and phrases; it **never computes and never decides**.
Output is templates + optional LLM gloss. **If AI speech ever contradicts the
math, trust is lost.**

### 17.5 Honest scope

Lumina is a logistics optimizer, **not a motivation engine**. It finds time;
it cannot create will. Success = no manual planning and never crossing
attendance limits — **not** feeling motivated.

### 17.6 Free by design

Telegram + Groq free tier + Neon free tier. **This is the moat against
$20+/mo AI schedulers.**

---

*Back to the top → [Lumina — Agentic Academic OS](#lumina-agentic-academic-os)*
