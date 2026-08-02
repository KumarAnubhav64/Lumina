# Lumina — Agentic Academic OS

Lumina is an agentic system that observes academic schedules, reasons about constraints (attendance, time, energy), and acts proactively to protect both institutional requirements and personal goals.

Lumina is **not a chatbot** — it's a task-oriented agent that notices opportunity and risk before you do.

> Full design philosophy, architecture, and roadmap live in [`design.md`](design.md) — this README is the practical, current guide.

## Current status

| Phase | Status |
| --- | --- |
| uv environment + data models (subjects, timetable, attendance) + Alembic migration on Neon | ✅ |
| **Slice A** — deterministic attendance math (bunk allowance, recovery, risk tiers) | ✅ |
| **Slice B** — deterministic free-gap detection | ✅ |
| **Slice C** — services layer, seed script, demo CLI, FastAPI endpoints | ✅ |
| **Slice D** — Telegram bot (1-tap attendance logging, proactive alerts) | ✅ |
| **Slice E** — LangChain + Groq agent (explains options, never decides) | ✅ |
| Deployment (cheap host; Neon + Groq stay managed) | ⏳ next |

The deterministic core is **complete and demoable** — no LLM required for anything above.

## Tech stack

Python 3.11 · [uv](https://docs.astral.sh/uv/) · FastAPI · SQLAlchemy 2 + Alembic · Neon Postgres · python-telegram-bot (Slice D) · LangChain + [Groq](https://console.groq.com) via `langchain-groq` (Slice E)

## Project structure

```
app/          FastAPI app, config, DB session
logic/        Pure, deterministic functions (attendance math, gap detection) — no DB, no I/O
services/     The only layer that touches the DB: maps ORM rows → logic types
models/       SQLAlchemy models (Subject, TimetableSlot, AttendanceLog)
scripts/      seed_demo.py (demo data) and demo.py (CLI report)
alembic/      Schema migrations
tests/        pytest suite (86 tests)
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
- **Gap nudges** — suggests something to do when you're in a ≥30-min free gap
- **Morning risk alert** — once a day at 08:00–09:00 if any subject is at risk (with the recovery-cliff warning)
- **Nudge discipline (§17.3)** — max 2 proactive nudges/day, never after 21:00, `/silent on|off` pauses everything

Commands: `/start`, `/report`, `/status`, `/silent on|off`, `/why <subject>`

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

## Roadmap

1. **Slice D** — Telegram bot: 1-tap attendance logging (inline buttons), nudge-disciplined proactive alerts
2. **Slice E** — LangChain + Groq agent that explains the deterministic options (`llama-3.3-70b-versatile` reasoning, `llama-3.1-8b-instant` nudges, `qwen/qwen3.6-27b` vision for timetable photos)
3. **Deployment** — bot + API on a cheap host (Render / Railway / Fly.io)

Product principles (one-tap data entry, nudge discipline, deterministic-first explanations) are specified in [`design.md`](design.md) §17.
