# Lumina — Architecture

How the system is shaped and how data flows through it. Every diagram here
is Mermaid and renders on GitHub. For the *why* behind each shape, see
[`tradeoffs.md`](tradeoffs.md); for philosophy and roadmap see
[`design.md`](../design.md).

---

## 1. System context (deployment)

One free Render web service runs **both** the FastAPI API and the Telegram
bot in webhook mode. Telegram pushes updates in (inbound traffic also keeps
the free instance awake); UptimeRobot pings `/healthz` every 5 minutes so
the 15-minute trigger loop keeps running while idle.

**Time.** The container runs in **UTC** no matter which region you pick, so
every user-facing clock (trigger windows, `/today`, plans, digest, exam
countdowns) is rendered in the **`TIMEZONE`** wall clock (default
`Asia/Kolkata`) via `app/time.py` — naive local datetimes everywhere, never
UTC, never server-local (see tradeoffs.md §1.3).

```mermaid
flowchart LR
    U["Telegram user"] <-->|"messages · photos · inline taps"| W["Lumina web service<br/>(Render free · uvicorn + PTB)"]
    W <-->|"webhook pushes · replies"| TG["Telegram Bot API"]
    W -->|"alembic upgrade head at boot"| DB[("Neon Postgres")]
    W -->|"vision · reasoning (Groq)"| GQ["Groq API"]
    KR["UptimeRobot"] -->|"GET /healthz · every 5 min"| W
    W -->|"keep instance awake"| KR
```

## 2. Layered architecture

The dependency rule is strict: **surface → services → logic**, and the LLM
sits at the edge, phrasing facts it never computed and data it never wrote
(design.md §11).

```mermaid
flowchart TB
    subgraph CLIENTS["Clients"]
        U["Telegram user"]
        HTTP["HTTP clients / scripts"]
    end

    subgraph WEB["app/ — FastAPI (the one Render web service)"]
        WEBHOOK["POST /webhook → PTB Application"]
        API["/api/* REST endpoints"]
        LIFE["lifespan: boots bot · registers webhook"]
        TIME["time.py — TIMEZONE wall clock<br/>now() / today() (naive local)"]
    end

    subgraph BOT["bot/ — Telegram surface"]
        H["handlers.py — commands · callbacks · photos"]
        TR["triggers.py — proactive specs (5-min job loop)"]
        MSG["messages.py — pure text + inline keyboards"]
        FMT["formatting.py — clean_agent_text · ██ bar charts"]
        SEND["send.py — send_guarded · run_completion<br/>(durable retry wrapper + dedupe marks)"]
        FLOWS["scan_flow / calendar_scan_flow<br/>in-memory confirm state"]
    end

    subgraph SVC["services/ — owns all DB access patterns"]
        DOMAIN["domain services<br/>attendance · timetable · activity · exam ·<br/>calendar · coverage · edit · digest · export"]
        VIS["vision.py — shared Groq image plumbing"]
        REDIS["redis_backend.py — one RedisLike interface<br/>Upstash · Memory · get_redis"]
        RQ["retry_queue.py — durable send-retry<br/>envelope · backoff · drain · breaker · dead-letter"]
        CACHE["cache.py — namespaced TTL cache"]
    end

    subgraph EXT["External state"]
        RS[("Upstash serverless Redis<br/>sorted set · strings · TTL")]
    end

    subgraph LOGIC["logic/ — pure deterministic core (no DB, no I/O)"]
        PURE["attendance · gaps · scheduling<br/>scan · calendar_scan · coverage · exams · export"]
    end

    subgraph AGENTS["agents/ — AI at the edge (phrase only)"]
        EXP["explainer.py — /ask why"]
        ASK["assistant.py — /ask"]
    end

    subgraph DATA["models/ — SQLAlchemy + Neon"]
        MODELS["subjects · timetable_slots · attendance_logs<br/>daily_activities · exams · subject_coverage ·<br/>calendar_events · bot_state · interaction_logs"]
    end

    GQ["Groq API"]

    U --> WEBHOOK
    HTTP --> API
    WEBHOOK --> H
    API --> SVC
    H --> MSG
    H --> FMT
    MSG --> FMT
    H --> FLOWS
    TR --> H
    H --> SEND
    TR --> SEND
    SEND --> SVC
    SEND --> RQ
    H --> SVC
    TR --> SVC
    SVC --> PURE
    SVC --> MODELS
    H --> EXP
    H --> ASK
    SVC --> VIS
    VIS --> GQ
    EXP --> GQ
    ASK --> GQ
    RQ --> REDIS
    REDIS --> RS
    CACHE -. "in-process (default)" .-> MC["MemoryCache<br/>(thread-safe TTL dict)"]
    CACHE -. "multi-instance future" .-> REDIS
```

## 3. The four data flows

**1 · Command / reply (e.g. `/today report`).**
Telegram pushes an update → `POST /webhook` → the PTB `Application` routes
to a handler → the handler opens a short DB session, delegates to a service
→ the service computes (possibly through pure logic) and returns rows →
`messages.py` renders text → the handler replies.

**2 · Photo ingestion (`/timetable scan`, `/academic calendar scan`).**
The handler downloads the photo bytes → `services/vision.py` downscales +
EXIF-rotates + re-encodes (token budget) → calls the Groq vision model →
the pure parser in `logic/` validates and normalizes → the user confirms
with inline buttons (state held in `bot/scan_flow.py` or
`bot/calendar_scan_flow.py`) → **only then** the service writes to the DB.
The model proposes; deterministic code decides.

**3 · Proactive triggers (every 5 min).**
The PTB job queue calls `bot/triggers.py`, which returns *specs*
(attendance prompts, gap nudges, risk alert, weekly digest) — never
messages. `bot/main.py` sends each through `bot/send.py::send_guarded`
(Slice O): on success it runs the dedupe completion (`mark_*_sent`); on a
transient Telegram error it enqueues a durable retry envelope in Upstash;
`Forbidden`/`BadRequest` are dropped + logged. A 20-s drainer job (plus a
boot-time sweep and a webhook-push backup) re-sends due envelopes with
backoff and runs the same completion on confirmed delivery — so the
one-shot guarantee holds even across retries.

**4 · REST API.**
`/api/*` endpoints are thin wrappers over the same services the bot uses,
so the HTTP surface and the bot can never disagree.

## 4. Photo scan — sequence

```mermaid
sequenceDiagram
    autonumber
    participant U as Telegram user
    participant B as Bot (handlers.py)
    participant V as services/vision.py
    participant G as Groq vision (qwen)
    participant P as logic/scan.py
    participant S as services/scan_service.py
    participant D as Neon Postgres

    U->>B: /timetable scan + photo
    B->>V: extract_timetable(image bytes)
    V->>V: EXIF-rotate · downscale ≤1024px · JPEG 85
    V->>G: image (reasoning_effort=none)
    G-->>V: JSON slots (think-blocks stripped)
    V->>P: parse + normalize + validate
    P-->>B: ParsedTimetable
    B->>S: match_subjects(parsed)
    S-->>B: preview (new vs existing)
    B-->>U: preview + ✅ Apply / ↩ Retry / ❌ Cancel
    U->>B: ✅ Apply
    B->>S: apply_timetable(parsed)
    S->>D: create missing subjects · replace slots
    D-->>S: commit
    S-->>B: result
    B-->>U: timetable updated (attendance untouched)
```

## 5. Trigger loop — flow

```mermaid
flowchart LR
    LOOP["PTB job queue · every 300 s"] --> Q["due_attendance_prompts · due_gap_nudges<br/>due_risk_alert · due_weekly_digest"]
    Q --> D{"discipline & dedupe<br/>silent mode · no nudges after 21:00<br/>(TIMEZONE wall clock) · daily proactive budget = 2<br/>unique (event_type, key) rows"}
    D -->|"ok"| SEND["send message · mark event sent"]
    D -->|"no"| SKIP["skip silently"]
    SEND --> Q
```

All the time windows above (08:00 risk alert, 21:00 nudge cutoff, Sunday
19:00 digest) are **`TIMEZONE` wall-clock times**, not UTC — a container in
Oregon must still fire the digest at 19:00 IST for an India-based user.

## 6. Data model — ER

Ten tables across four concerns. The academic domain hangs off `subjects`;
`daily_activities` and `calendar_events` are standalone (goals reference no
rows; a calendar event only carries a date). The bot tables are operational
state, not domain data.

Composite unique keys (not expressible as a single `UK` marker):
`attendance_logs(subject_id, date)` — one log per class instance;
`exams(subject_id, exam_date, label)`; `interaction_logs(event_type, key)`
— the dedupe that makes triggers one-shot; `calendar_events(event_date,
title)`.

```mermaid
erDiagram
    SUBJECT ||--o{ TIMETABLE_SLOT : "has"
    SUBJECT ||--o{ ATTENDANCE_LOG : "logged"
    SUBJECT ||--o{ EXAM : "scheduled"
    SUBJECT ||--o| SUBJECT_COVERAGE : "tracked"

    SUBJECT {
        int id PK
        varchar name
        varchar code UK
        varchar professor_name
        float target_attendance_percentage
    }
    TIMETABLE_SLOT {
        int id PK
        int subject_id FK
        enum day_of_week
        time start_time
        time end_time
        varchar room_number
        bool is_lab
    }
    ATTENDANCE_LOG {
        int id PK
        int subject_id FK
        date date
        enum status
        varchar notes
    }
    EXAM {
        int id PK
        int subject_id FK
        date exam_date
        varchar label
        datetime created_at
    }
    SUBJECT_COVERAGE {
        int id PK
        int subject_id FK
        int total_topics
        int covered_topics
        datetime updated_at
    }
    DAILY_ACTIVITY {
        int id PK
        varchar name UK
        int minutes_per_day
        int min_minutes_per_day
        datetime created_at
    }
    CALENDAR_EVENT {
        int id PK
        date event_date
        varchar title
        varchar kind
        datetime created_at
    }
    BOT_STATE {
        varchar key PK
        varchar value
    }
    CONVERSATION_MESSAGE {
        int id PK
        bigint chat_id
        varchar role
        text content
        datetime created_at
    }
    INTERACTION_LOG {
        int id PK
        varchar event_type
        varchar key
        datetime created_at
    }
```

## 7. Component map

| Layer | Path | Responsibility | Talks to the DB? |
| --- | --- | --- | --- |
| API + bot host | `app/` | FastAPI app, `/webhook`, REST endpoints, lifespan (boots bot + webhook); `time.py` renders the `TIMEZONE` wall clock | Opens sessions, delegates to services |
| Telegram surface | `bot/` | Parse updates, reply, run the trigger loop, in-memory confirm flows; `formatting.py` sanitizes LLM text and renders bar charts; `send.py` wraps every trigger send with a durable retry | Opens short sessions, delegates to services |
| Domain services | `services/` | The **only** place business queries live (CRUD, scan, digest, export) | Yes — via SQLAlchemy sessions |
| Redis layer | `services/redis_backend.py` + `retry_queue.py` + `cache.py` | One injected `RedisLike` interface (Upstash prod / in-memory tests); durable send-retry queue with backoff, breaker, dead-letter (Upstash); namespaced TTL cache — **in-memory by default** (`MemoryCache`, thread-safe TTL dict), Redis-backed only for a future multi-instance slice | Queue talks to Upstash; the cache stays in-process |
| Pure logic | `logic/` | Attendance math, gap detection, scheduling, parsers, CSV — no imports of DB/models | **No** — pure functions only |
| Agents | `agents/` | Phrase explanations/answers over computed facts | **No** — receives strings, returns strings |
| Models | `models/` | SQLAlchemy tables (portable column types) | — (definition only) |

## 8. Invariants the diagrams encode

1. **Dependency direction is one-way**: `bot/` + `app/` → `services/` →
   `logic/` + `models/`. Nothing under `logic/` imports services or models.
2. **The LLM never computes and never writes** — it appears only at the
   edges (`agents/`, the vision model) and only receives computed facts.
3. **The bot and the API share the same services**, so they can't diverge.
4. **Nothing is written without confirmation** in photo flows, and every
   proactive message has a dedupe key.
5. **`messages.py` is pure** — rendering never touches the DB, so it is
   exhaustively unit-testable.
6. **All user-facing clocks are `TIMEZONE` wall-clock** (via `app/time.py`)
   — never UTC, never the container's local time.
7. **Only two views use HTML parse mode** — `/timetable` and the syllabus
   coverage table, both fully-escaped `<pre>` blocks (the `/academic`
   overview escapes its plain sections to join one safely); every other
   message is plain text, so Telegram can never reject or mangle a reply.
   New HTML messages must follow the same escape-everything rule
   (`bot/formatting.py` + the shared `_aligned_table` in `messages.py`).
8. **Every trigger send is retry-durable and dedupe-once** — the trigger
   loops send only through `send_guarded`; `mark_*_sent` completions run
   only on confirmed delivery (fresh or re-sent), never on enqueue, so a
   retried nudge can't double-fire. Permanent errors (`Forbidden`,
   `BadRequest`) are dropped, not queued.
9. **The cache is in-memory, the queue is durable** — the TTL cache runs on
   a thread-safe in-process dict (`MemoryCache`) by default: one Render
   instance ⇒ in-process cache is correct and costs nothing
   (`multi-user-plan §5`); a bare `Cache()` caches, never no-ops. Only the
   send-retry queue talks to Upstash (durability across sleep). Upstash
   down or unconfigured → enqueue degrades to today's fire-and-forget
   behavior, logged once, never blocking a send. Tests always run against
   in-memory fakes — the suite never touches the network.
