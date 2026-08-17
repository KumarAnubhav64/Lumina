# Lumina — Agentic Academic OS

<p align="center">
  <a href="https://github.com/KumarAnubhav64/Lumina/actions"><img src="https://img.shields.io/github/actions/workflow/status/KumarAnubhav64/Lumina/tests.yml?label=CI&logo=github" alt="CI"></a>
  <img src="https://img.shields.io/badge/coverage-86%25-2ea44f" alt="86% test coverage">
  <img src="https://img.shields.io/badge/cost-%240%2Fmo-brightgreen" alt="runs on free tiers">
</p>

A Telegram bot that **watches your college timetable and negotiates your free
time** — it logs attendance in one tap, tells you *exactly how many classes you
can skip before the 75% cliff*, schedules your daily goals into your free gaps,
and nudges you before it's too late.

<img src="assets/demo.jpeg" alt="Lumina demo — one-tap logging, the recovery-cliff alert, a gap nudge, and a /scan preview" width="300">

**The one architectural idea:** a **deterministic core** does all the math —
attendance risk, gap detection, scheduling, negotiation — and the LLM only
*phrases* the results. Lumina never guesses a number and never decides for you;
it notices opportunity and risk before you do.

**Where to go next:** [`design.md`](design.md) is the philosophy ·
[`docs/architecture.md`](docs/architecture.md) has the diagrams ·
[`docs/tradeoffs.md`](docs/tradeoffs.md) documents every trade-off. Or keep
scrolling for the practical, current guide.

## Current status

| Phase | Status |
| --- | --- |
| uv environment + data models (subjects, timetable, attendance) + Alembic migration on Neon | ✅ |
| **Slice A** — deterministic attendance math (bunk allowance, recovery, risk tiers) | ✅ |
| **Slice B** — deterministic free-gap detection | ✅ |
| **Slice C** — services layer, seed script, demo CLI, FastAPI endpoints | ✅ |
| **Slice D** — Telegram bot (1-tap attendance logging, proactive alerts) | ✅ |
| **Slice E** — LangChain + Groq agent (explains options, never decides) | ✅ |
| **Slice F** — timetable from photo (`/scan`, vision extraction → confirm → DB) | ✅ |
| **Slice G** — read-only `/ask` (conversational Q&A over computed facts, with memory) | ✅ |
| **Slice H** — daily activity goals (`/add DSA 4h`), scheduled deterministically into free gaps | ✅ |
| **Slice I** — habit negotiation: minimum-viable-effort floors (`/add DSA 4h min 1h`), busy-day scaling, plans renegotiate on timetable change | ✅ |
| **Slice J** — exams w/ countdowns, syllabus coverage, calendar ingestion (text + photo), manual `/edit`, weekly digest, CSV export | ✅ |
| **Slice K** — **Brain** (ADHD idea inbox): command-gated capture, one-tap edit/done/delete, Obsidian-style folders + `#tags`, `/docs` markdown export, **`/vault` Obsidian ZIP**, `/inspire` brainstorm, **`/recommend` agentic command picker** | ✅ |
| **Slice L** — consolidate the command surface to **11 umbrella commands** (`/today`, `/goal`, `/timetable`, `/academic`, `/idea`…); old names become hidden aliases, `/recommend` surfaces the right one | ✅ |
| **Slice M** — the **one rule**: per-gap self-stated plans (`gap_plans`) — the bot asks what *you* will do in each free gap, then reminds you with your own words when ~15 min remain | ✅ |
| **Slice O** — **fail-safe messaging**: durable send-retry queue on Upstash serverless Redis (free tier) + the §5 TTL cache seam — no nudge is silently lost to a 429/network blip/cold start | ✅ |
| **Deployment** — Render free blueprint, bot webhook mode, keep-alive guide | ✅ (guide below) |

The deterministic core is **complete and demoable** — no LLM required for anything above.

## Tech stack

Python 3.11 · [uv](https://docs.astral.sh/uv/) · FastAPI · SQLAlchemy 2 + Alembic · Neon Postgres · python-telegram-bot (Slice D) · LangChain + [Groq](https://console.groq.com) via `langchain-groq` (Slice E)

## Architecture at a glance

```mermaid
flowchart LR
    TG["Telegram user"] <-->|"commands · photos · inline taps"| WEB["Lumina web service<br/>(FastAPI + PTB bot · Render free)"]
    WEB -->|"15-min trigger loop"| TR["Triggers<br/>attendance · gaps · risk · weekly digest"]
    WEB -->|"/scan · calendar scan"| VIS["Vision pipeline<br/>downscale → qwen → confirm"]
    WEB -->|"/why · /ask"| LLM["Groq LLM<br/>phrases — never computes or writes"]
    WEB --> SVC["Services layer<br/>(the only DB-touching layer)"]
    SVC --> LOGIC["Pure deterministic core<br/>attendance math · gaps · scheduling"]
    SVC --> DB[("Neon Postgres")]
    KR["UptimeRobot"] -->|"GET /healthz every 5 min"| WEB
```

The full layered diagram, the four data flows, the photo-scan sequence, and
the component map live in [`docs/architecture.md`](docs/architecture.md).

## Project structure

```
app/          FastAPI app, config, DB session, TIMEZONE wall-clock helpers (time.py)
logic/        Pure, deterministic functions (attendance math, gap detection) — no DB, no I/O
services/     The only layer that touches the DB: maps ORM rows → logic types
models/       SQLAlchemy models (Subject, TimetableSlot, AttendanceLog)
scripts/      seed_demo.py (demo data) and demo.py (CLI report)
alembic/      Schema migrations
tests/        pytest suite (705 tests · 86% coverage · CI on every push)
docs/         engineering trade-offs (tradeoffs.md) + architecture & diagrams (architecture.md)
```

## Setup

```bash
uv sync                          # create the environment (Python 3.11)
# create a .env with the variables below (never commit it — it's gitignored)
uv run alembic upgrade head      # apply migrations to the database
```

Required environment variables (`.env`):

| Variable | Purpose |
| --- | --- |
| `DATABASE_URL` | Neon Postgres connection string |
| `TELEGRAM_BOT_TOKEN` | Bot token from @BotFather (needed for Slice D) |
| `GROQ_API_KEY` | Groq API key from console.groq.com (needed for Slice E) |
| `ALLOWED_CHAT_IDS` | Comma-separated Telegram user ids allowed to use the bot (e.g. `123456789`) |
| `TIMEZONE` | IANA zone for triggers/status/plans — **defaults to `Asia/Kolkata`** (Render containers run in UTC; without this, the 08:00 risk alert, gap nudges, and Sunday digest fire at the wrong hour) |
| `UPSTASH_REDIS_REST_URL` · `UPSTASH_REDIS_REST_TOKEN` | Upstash serverless Redis REST credentials (from the Upstash console → database → REST API) — **optional**; unset → in-memory fallback (no durability, but the bot works) |
| `RETRY_BASE_DELAY` · `RETRY_MAX_DELAY` · `RETRY_MAX_ATTEMPTS` · `RETRY_POLL_SECONDS` | Retry backoff tuning — defaults 30 s / 900 s (15 min) / 4 attempts / 20 s poll |

## Run the demo

```bash
# 1. Seed demo data (4 subjects, weekly timetable, attendance history tuned to
#    show all three risk tiers + the recovery cliff). Wipes the demo tables.
uv run python scripts/seed_demo.py --yes

# 2. Attendance risk report + a day's gaps (default: today)
uv run python scripts/demo.py
uv run python scripts/demo.py --date 2026-08-03

# 3. API
uv run uvicorn app.main:app --reload
#   GET http://127.0.0.1:8000/api/attendance/risk
#   GET http://127.0.0.1:8000/api/timetable/gaps?date_str=2026-08-03

# 4. Tests
uv run pytest
```

## Run the bot (Slice D)

```bash
# add your Telegram user id to .env: ALLOWED_CHAT_IDS=<your numeric id>
uv run python -m bot.main
```

What it does (all deterministic — no LLM):
- **1-tap attendance logging** — a few minutes after each class ends, it sends inline buttons (✅ Present / ❌ Absent / ↪ Cancelled); one tap logs it
- **Gap nudges (the one rule)** — when a ≥30-min gap starts, the bot asks *what will YOU do in it*; your reply is quoted back mid-gap ("You said: …"). Self-generated plans beat suggestions (Gollwitzer & Sheeran, 2006)
- **Morning risk alert** — once a day at 08:00–09:00 if any subject is at risk (with the recovery-cliff warning)
- **Nudge discipline (§17.3)** — max 2 proactive nudges/day, never after 21:00, `/silent on|off` pauses everything

**The command surface is deliberately 11 words** (ADHD-first — decision
paralysis is the enemy; the old 23-name flat list is gone from the menu):

| Command | What it does |
| --- | --- |
| `/today` | your day: classes, gaps, plan, risk · `/today report` · `/today week` · `/today export` |
| `/goal` | daily goals — list, add, remove (`/goal add DSA 4h`) |
| `/timetable` | the week — view, `/timetable scan` a photo, edit slots |
| `/academic` | exams · calendar · syllabus in one view |
| `/idea` | the Brain — save, view, `tree`, `docs`, `vault` |
| `/inspire` | ideas into 5-minute next steps |
| `/ask` | Q&A from your facts · `/ask why <subject>` |
| `/recommend` | the best command for right now |
| `/silent on|off` · `/cancel` | pause/resume nudges · abort a pending flow |

Every old flat name (`/status`, `/report`, `/scan`, `/edit`, `/exam`,
`/calendar`, `/syllabus`, `/add`, `/activities`, `/remove`, `/ideas`,
`/docs`, `/vault`, `/digest`, `/export`, `/why`) still works as a hidden
**alias** — nothing breaks, the menu is just short. Type `/` in Telegram
to see the tappable menu; `/recommend` suggests the right one when you're
stuck.

### Slice F — timetable from a photo

`/scan` — send a photo of your weekly timetable; the vision model
(`qwen/qwen3.6-27b`) extracts it into JSON, the deterministic parser in
`logic/scan.py` validates it, and you confirm with inline buttons
(✅ Apply / ↩ Retry / ❌ Cancel) before anything is written. New subjects are
created automatically; existing ones are matched by code/name so **attendance
history is never touched** — only `timetable_slots` are replaced. The same
vision pipeline is exposed as `POST /api/timetable/scan` (base64 image →
parsed preview, no write).

The extraction pipeline is tuned for real grid timetables (like IIIT
Ranchi's — merged LUNCH rows, labs spanning two time columns, `am`/`pm`
headers, a course-reference table below the grid):

- **Image pre-processing** — the photo is downscaled to ≤1024px and
  re-encoded as JPEG so the vision call fits the free-tier token budget
  (huge photos starved the answer; see the thinking-mode note below).
- **`reasoning_effort="none"`** — qwen's default thinking mode could burn
  the whole output budget before emitting any JSON. Disabling it produces
  direct, clean structured output (~3 s per scan, live-verified on a
  faithful replica of the B-303 timetable: all 8 subjects resolved from the
  reference table, merged labs collapsed to one slot, lunch skipped).
- **Corrective retry** — if the model's first response isn't valid JSON, one
  retry is made with an explicit "output only JSON" instruction.
- **Robust parser** — accepts both object and top-level-array output,
  `a.m.`/`p.m.` dotted forms, and bare 12-hour PM times.

Vision extraction is approximate (the model can misread a code or land a
merged cell on one column), so **always review the preview** — the flow
applies nothing until you tap ✅ Apply.

### Slice G — the read-only /ask assistant

`/ask <question>` answers questions about your situation — e.g. *"which
subject can I safely skip this week?"* — conversationally, with memory of
previous turns (stored in `conversation_messages`). It is **read-only**:
the LLM receives a rendered world state (attendance snapshots, today's
classes, gaps, weekly schedule) computed by the deterministic core and is
instructed to use only those facts, never to compute, and to refuse any
action (logging, changing, deleting). Without a `GROQ_API_KEY` it falls
back to a deterministic digest. Also exposed as `POST /api/ask`
(stateless — stores nothing, writes nothing).

### Slice H — daily activity goals

`/add DSA 4h` (or `/add Japanese 30min`) stores a personal daily goal —
*self-study*, not a class: no attendance is tracked. The deterministic
core then schedules every goal into the day's free gaps (`/activities`
shows today's plan): **between-class gaps fill first** (largest first —
that's where the gap nudges fire), with the end-of-day window
(last class → 22:00) as overflow. Anything that still doesn't fit is
reported, never invented. The gap nudge names the scheduled session
("DSA — 1h") instead of guessing. Also exposed via
`GET /api/activities`, `POST /api/activities`, `DELETE /api/activities/{name}`,
and `GET /api/activities/plan`.

Example (real Monday):

```
09:55-13:30  DSA (215 min)   ← between-class gap
16:25-16:50  DSA (25 min)    ← overflow
16:50-17:20  Japanese (30 min)
```

### Slice I — habit negotiation (minimum-viable-effort)

Every daily goal can carry a **viable floor**: `/add DSA 4h min 1h`. The
planning core (`plan_for_day`) now negotiates (design.md §10 Phase 2,
deterministically):

- **Full first, floor second** — a goal that can't fit in full is
  renegotiated down to its floor (never abandoned if the floor fits), and
  the plan reports it: "📉 DSA: goal 4h, fit 1h — scaled down."
- **Busy-day scaling** — a day with ≥5 classes scales every goal to 50%,
  and `min` can never be undercut.
- **Plans renegotiate automatically** — plans are computed on demand, so
  editing/scanning the timetable instantly re-plans the day.

Without an explicit `min`, a default of `max(15, minutes//4)` applies.

### Slice J — exams, syllabus, calendar, edit, digest, export

- **`/academic exam`** (alias `/exam`) — `add <subject> <YYYY-MM-DD>
  [label]` (e.g. `/academic exam add DBMS 2026-11-10 Endsem`). `/today`
  and `/academic exam` show the countdown plus the
  *classes-left-before-the-exam* constraint: "📝 DBMS (Endsem): in 10d — 6
  classes left".
- **`/academic syllabus`** (alias `/syllabus`) — `/academic syllabus DBMS
  18/25` tracks covered/total topics (AHEAD/ON_TRACK/BEHIND); the risk
  picture now includes how much of the syllabus is already done.
- **`/academic calendar`** (alias `/calendar`) — text ingestion
  (`/academic calendar add 2026-08-15 Independence Day`, kind
auto-detected as HOLIDAY/EXAM/OTHER) or **photo ingestion**
  (`/academic calendar scan` → Groq vision → confirm → write, same flow
  as `/timetable scan`). A HOLIDAY event makes that date a free day in the
  activity plan.
- **`/timetable edit`** (alias `/edit`) — fix a single timetable slot
  without re-scanning a photo (re-scan replaces *everything*):
  `/timetable edit mon 09:00-09:55 DBMS R-101`,
  `/timetable del mon 09:00`, `/timetable clear`.
- **`/today export`** (alias `/export`) — full attendance history as a CSV
  document.
- **`/today week`** (alias `/digest`) — the deterministic week-in-review
  (also sent automatically Sundays 19:00, once per week, gated by
  `/silent`).

All of Slice J is also exposed via the API: `/api/exams`, `/api/syllabus`,
`/api/calendar/events`, `/api/timetable/slots`, `/api/attendance/export`
(CSV), `/api/digest/weekly`.

### Slice K — the Brain (ADHD idea inbox)

Lumina pivots toward ADHD: thoughts evaporate, so capture is **explicit
and friction-light — but never automatic**. Messages and photos are only
saved when you say so (`/idea <text>`, `/idea photo`); unhandled messages
are ignored, so the bot never quietly hoards your chat. Every save replies
with one-tap buttons — 📖 View, ✏️ Edit (the next message rewrites it),
✅ Done, 🗑 Delete (with a confirm).

- **`/idea <text>`** — save a text idea; **`/idea photo`** — the next photo
  you send becomes an idea (its caption is the text)
- **`/idea tree`** — an **Obsidian-style folder tree** (Inbox + nested
  folders with open counts); `/idea tree <folder>` opens one folder (e.g.
  `/idea tree projects/app-ideas`), `/idea tree <#tag>` filters by tag
  (the old `/ideas` name still works). When nothing is filed yet it falls
  back to the flat list, so a fresh brain stays low-friction.
- **`/idea`** — `/idea <id>` (view), `/idea folder <id> <path>` (file it;
  no path = back to Inbox), `/idea edit <id> <text>`, `/idea tag <id>
  #a #b` (set tags; no tags = clear), `/idea done <id>`, `/idea del <id>`
- **Folders** — nested paths like `projects/app-ideas`, exactly like
  Obsidian: a folder exists because ideas are filed in it (no empty-folder
  ceremony). `logic/folders.py` normalizes paths deterministically;
  `/docs` exports grouped by folder.
- **`/idea docs`** — compile every idea into a **markdown plan document**
  (`brain_plan.md`, grouped by folder: Inbox first, then folders
  alphabetically, open before done; the old `/docs` still works)
- **`/idea vault`** — download your brain as an **Obsidian vault**
  (`brain_vault.zip`; the old `/vault` still works):
  one `.md` note per idea at its folder path, Obsidian-style YAML
  frontmatter (tags, status, dates), a README home note with the folder
  tree, and `[[wiki-links]]` between related notes (shared tags/folders) so
  Obsidian's graph view has real edges. Unzip anywhere → "Open folder as
  vault" (`logic/vault.py` builds it deterministically; also exposed as
  `GET /api/ideas/vault`)
- **`/inspire`** — chunk open ideas into **5-minute next steps** (momentum
  beats motivation) + related ideas, or `/inspire <topic>` to brainstorm
  fresh ones; `/inspire <#tag>` chunks only that tag's ideas. Groq-powered;
  without a key it falls back to a deterministic thinking scaffold.
- **Tags** — `#hashtags` in an idea's text become tags automatically
  (case-insensitive, sorted); `/idea tag` sets them manually (handy for
  photo-only ideas). Tags and folders are independent dimensions, like in
  Obsidian.
- **`/today`** shows your open-idea count. Resurfacing is **on-demand
  only** — the Brain never nudges (nudge discipline §17.3).

Photos are stored by Telegram `file_id` (free tier: the image lives on
Telegram's CDN). Exposed via `/api/ideas` (CRUD, `?tag=`/`?folder=`
filters), `/api/ideas/folders` (the tree), and `/api/inspire`
(`tag` field).

### Slice L — the 11-command surface (consolidation)

ADHD-first: 23 flat commands is a wall of options, and decision paralysis
is the enemy. The surface is consolidated into **11 umbrella commands** —
one word per *family* of actions, subcommands for the rest:

- `/today` = status · report · digest · export
- `/goal` = list · add · remove daily goals
- `/timetable` = view · scan (photo) · edit slots
- `/academic` = exams · calendar · syllabus
- `/idea` = save · view · `tree` (the explorer) · `docs` · `vault`
- `/ask` = Q&A · `why <subject>` (the old `/why` explainer)

Each umbrella dispatches to the *same* handler the old flat command used
(`bot/handlers.py` — behavior is identical, only the surface shrank). The
old names remain registered as **hidden aliases** (`bot/commands.py`
`ALIASES` — documented, drift-guard-tested, not advertised). The Telegram
`/` menu (`setMyCommands`) now shows just the 11.

### Slice M — the "one rule" (per-gap plans)

The research-backed upgrade from the ADHD audit
([`docs/adhd-research.md`](docs/adhd-research.md)): a plan you state
*yourself* sticks ~2× better than one handed to you (Gollwitzer & Sheeran,
2006, d = 0.65). So the gap nudge no longer tells you what to do — it asks.

- **Gap start** — instead of "Want to do DSA?", the bot asks: *"Free for 60
  minutes until DSA at 11:00. What's the ONE thing you'll do? Reply with
  your plan — or tap Skip."* Your scheduled activity, if any, shows as a
  hint, not a command.
- **You reply** — "do 1 DSA problem and revise sorting" → stored per gap
  (the `gap_plans` table) → *"🎯 Got it — I'll remind you when there's ~15
  minutes left."*
- **~15 min before the gap ends** — the reminder quotes *you*: *"⏰ You
  said: do 1 DSA problem and revise sorting. ~15 min left. Go?"* with
  ▶ Start now / Skip. Skip = dropped, no guilt, no streak.
- **Discipline preserved (§17.3)** — the ask is a *functional question*
  (gated by `/silent` and 21:00, not budgeted); the reminder is the
  budgeted nudge and counts toward the 2/day proactive budget.

### Slice K+ — /recommend, the agentic command picker

With the surface consolidated, `Lumina tells you which of the 11 is
useful **right now**: `/recommend` reads the computed situation
(attendance risk, current gap, exams inside a week, open/unfiled ideas,
goals that didn't fit, calendar, silent mode) and ranks the best commands
deterministically (`logic/recommend.py` — same priority logic in the API);
the LLM (`agents/recommender.py`) phrases the top picks into a short, warm
answer, or a deterministic template without `GROQ_API_KEY`. It
**recommends only — never acts** (design.md §17.4), and it's on-demand
only (nudge discipline §17.3). `/today` ends with a one-line hint pointing
at it. Also `GET /api/recommend` (deterministic JSON: situation + ranked
suggestions).

Example: free 45 min before DBMS, exam in 3 days, 5 open ideas →
"`/goal` — 45 free minutes now · `/inspire` — chunk your 5 open
ideas · `/academic exam` — DBMS (in 3d), countdown and classes left".

### Slice E — the LLM explainer

`/why DBMS` (or `GET /api/attendance/explain?subject=DBMS`) asks the agent
whether to attend: the deterministic core computes the facts, the LLM
(`llama-3.3-70b-versatile` via `langchain-groq`, temperature 0) phrases the
recommendation. The LLM **never computes or touches the database** (§11).
Without a `GROQ_API_KEY` it falls back to a deterministic template, so it
works out of the box.

Example CLI output — note the recovery-cliff column, the product's hero insight:

```
DBMS      40  30  75.0%  🟡 WARNING   0   0  skip 1 -> 3
DSA       40  36  90.0%  🟢 SAFE      8   0  skip 1 -> 0
Networks  40  20  50.0%  🔴 CRITICAL  0  40  skip 1 -> 43
Gaps: 10:00-11:00 (60 min) before DSA | 12:00-14:00 (120 min) before Networks
```

### Slice O — no nudge is silently lost (durable send-retry queue)

Every proactive message now goes through **`send_guarded`**
(`bot/send.py`): on a transient Telegram error (429, network blip, timeout
during a cold start) the message is enqueued as a JSON envelope in a Redis
sorted set (Upstash serverless Redis — **survives the free instance
sleeping**), and a drainer re-sends it with exponential backoff
(30 s → 60 s → 2 m → 4 m, capped at 15 m; a 429's `RetryAfter` wins).

- **The dedupe contract is unchanged** — the `mark_*_sent` completion runs
  only on *confirmed* delivery (never on enqueue), so a re-sent nudge never
  double-fires and never double-logs.
- **Permanent errors are dropped, not retried** — `Forbidden` (you blocked
  the bot) and `BadRequest` (malformed) are logged and discarded; retrying
  them would be spam forever.
- **Fail-safe details** (docs/redis-retry-plan.md §7): poison-pill guard
  (one corrupt envelope can't stall the drainer), boot-time sweep (queued
  nudges fire within seconds of the instance waking), a global circuit
  breaker (5 consecutive failures → 5-min pause), a 500-envelope queue cap,
  and a 7-day dead-letter TTL.
- **The drainer runs three ways**: the 20-s job queue, right after webhook
  registration (boot recovery), and as a free backup on every webhook push.
- **`/healthz` tells the truth**: `queue_depth`, `queue_backend`
  (`upstash`/`memory`), `cache_backend` (`memory` by default),
  `last_drain_unix`, `last_trigger_unix`.
- **Cache is in-memory by default** (`services/cache.py`) — a real,
  thread-safe TTL dict (`MemoryCache`), always available, zero network,
  zero Upstash command budget. Per `multi-user-plan §5`: one Render
  instance ⇒ an in-process cache is correct and costs nothing — Upstash is
  reserved for the durable retry queue. A Redis-backed variant
  (`Cache(backend=get_redis())`) exists behind the same interface for the
  future multi-instance slice. A bare `Cache()` actually caches — it's
  never a silent no-op. Wiring the first cache users (risk report,
  `/recommend`) is the next step.

Tests run entirely against in-memory fakes — the suite never touches the
network. The cache always works in-process; without the Upstash env vars
the retry queue degrades to today's fire-and-forget behavior — no crash,
no block.

### Message formatting — the chat reads clean (ADHD-first)

Everything Lumina sends is **plain, scannable text** — never raw markdown
syntax. Three rules live in `bot/formatting.py`:

- **LLM output is sanitized.** `/ask`, `/ask why`, `/inspire`, and
  `/recommend` answers pass through `clean_agent_text()` before sending:
  `## Headers` become plain lines, `- bullets` become `• bullets`, and
  `**bold**`, `` `code` ``, and `[links](url)` are stripped to their text.
  Idea ids like `#5` and `#tags` are **kept** — they're not headings. The
  agent prompts also ask for plain text in the first place, so the
  sanitizer is a safety net, not a crutch (it's applied on both the bot
  and the `/api/*` surfaces).
- **Numbers become charts.** Attendance reports, risk alerts, syllabus
  coverage, and the weekly digest render every percentage as a one-glance
  bar: `78%` → `████████░░`.
- **Tables where they count.** Two views use Telegram HTML parse mode
  (the only messages that do): `/timetable` and the syllabus coverage
  table in `/academic`. Both are compact aligned monospace `<pre>` tables
  — the only place actual columns survive in a Telegram chat — built by
  one shared helper (`_aligned_table`). They're deliberately narrow
  (≈40 display cells, 3-letter days, header rule only, no per-row
  borders) so they render unwrapped on a phone screen:

  ```
  Day  Time         Subject  Room
  ───  ───────────  ───────  ─────
  Mon  09:00-09:55  DBMS 🧪  R-101
  Wed  09:00-09:55  DBMS     R-105
  ```

  The syllabus table shows `Done / Total / Pct` with one-glance status
  dots (`🟢 AHEAD · 🟡 ON_TRACK · 🔴 BEHIND`). Every cell is
  HTML-escaped (a subject named `C & C++` can't break the markup — the
  `/academic` overview escapes its plain sections too), padding is
  display-width-aware so the 🧪 emoji never knocks a column out of line,
  and over-long subjects truncate with `…`. See `docs/tradeoffs.md` §6.6
  for why these are the only HTML messages in the whole bot.

## Timezone

Render containers run in **UTC** no matter which region you pick, but every
user-facing clock in Lumina (trigger windows, `/status`, `/ask`, plans,
digest, exam countdowns, calendar) reads the **`TIMEZONE`** env var —
[IANA name](https://en.wikipedia.org/wiki/List_of_tz_database_time_zones),
default `Asia/Kolkata`. Locally your machine's clock is used, so `uv run
python -m bot.main` needs no `TIMEZONE`; on Render the blueprint sets it.

## Deploy to Render (free)

One free web service runs **both** the FastAPI API and the Telegram bot in
**webhook mode** (Telegram pushes updates to the app — inbound traffic —
which also keeps the free instance awake). Neon + Groq stay managed, so the
total running cost is **$0**.

1. **Push this repo to GitHub** (required for Render Blueprints).
2. **Render → New → Blueprint → connect the repo** — it reads `render.yaml`
   (Python runtime, `pip install -r requirements.txt`, `uvicorn` start,
   `/healthz` health check).
3. **Set the env vars in the dashboard** (marked `sync: false` in the
   blueprint): `DATABASE_URL`, `TELEGRAM_BOT_TOKEN`, `GROQ_API_KEY`,
   `ALLOWED_CHAT_IDS`, `PUBLIC_WEBHOOK_URL`
   (`https://lumina.onrender.com/webhook`), a random `WEBHOOK_SECRET`
   (generate one with `python -c "import secrets; print(secrets.token_hex(16))"`),
   and (Slice O) `UPSTASH_REDIS_REST_URL` + `UPSTASH_REDIS_REST_TOKEN`
   from your Upstash database's REST API tab — the durable retry queue and
   cache run on them ($0 free tier). Unset, the bot degrades gracefully to
   in-memory fire-and-forget.
4. **Deploy**, then open `https://lumina.onrender.com/healthz` →
   `{"status": "ok", "queue_depth": 0, "queue_backend": "upstash",
   "cache_backend": "memory"}` — the fields tell you the retry queue is
   armed on Upstash and the cache is the always-available in-memory one.
5. **Keep it awake**: add a free **UptimeRobot** HTTP monitor (5-min
   interval) on the `/healthz` URL — inbound pings stop the free instance
   from sleeping, so the 15-minute trigger loop keeps running.
6. **Stop the local polling bot** once Render is live (polling and webhook
   both claim the same token — the two would fight for updates).

Caveats (free tier): the instance sleeps after ~15 min without inbound
traffic, so the UptimeRobot monitor is what keeps it alive; after a sleep
the first message has a ~30 s cold start. The blueprint starts in webhook
mode automatically whenever `PUBLIC_WEBHOOK_URL` is set — locally (unset)
the API runs botless and `uv run python -m bot.main` still polls.

**Reverting to local polling** (e.g. you tear down the Render service):
the webhook stays registered, so local polling would hit Telegram 409s.
Clear it once with:

```bash
uv run python -c "import os, dotenv; dotenv.load_dotenv(override=True); \
from telegram import Bot; import asyncio; \
asyncio.run(Bot(os.environ['TELEGRAM_BOT_TOKEN']).delete_webhook())"
```

## Roadmap (next)

Slices A–J are all shipped and deployed. What remains is Layer-2 work from
[`design.md`](design.md) §4/§10, in rough priority order:

1. **Energy-aware goal selection** — beyond floors + busy-day scaling, pick goals by time-of-day and recent load
2. **Per-goal time preferences** — replace the single 22:00 end-of-day constant with per-goal windows
3. **One-time timetable exceptions** — a Monday lecture moved to Tuesday *just this week* (the HOLIDAY calendar event covers "no classes", not "moved classes")
4. **Multi-user** — user scoping on every table (today: single-user allowlist)
5. **Web dashboard** — the Telegram surface + HTTP API cover today's needs
6. **ICS/`.ics` import**, MCP servers, local models, offline mode — Layer-2 goals; deferred until the deterministic core earns them

Product principles (one-tap data entry, nudge discipline, deterministic-first explanations) are specified in [`design.md`](design.md) §17.
