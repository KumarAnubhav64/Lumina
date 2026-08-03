Lumina — Agentic Academic OS (Personal Project)

Lumina is an agentic system that observes academic schedules, reasons about constraints (attendance, time, energy), and acts proactively to protect both institutional requirements and personal goals.

This repository is the living codebase for Lumina — a system designed to grow from a college MVP into a personal autonomous assistant over time.

1. Why Lumina Exists

College life forces students to juggle:

rigid timetables

attendance constraints (e.g. 75%)

syllabus coverage

personal learning goals (DSA, languages, skills)

Existing tools are:

passive (to-do lists, calendars)

manual (constant planning)

non-negotiating (fixed reminders)

Lumina exists to negotiate time on the user’s behalf.

Lumina is not a chatbot.
Lumina is a system that notices opportunity and risk before the user does.

2. What This Project Is (and Is Not)
Lumina IS

a task-oriented AI agent

a stateful system with memory

a proactive assistant

a long-term personal project

Lumina IS NOT

a generic chat interface

a habit streak tracker

a motivation app

an LLM wrapper

3. Core Design Philosophy
3.1 Agent First, Not Chat First

Agents emerge from:

state

rules

triggers

reasoning

Not from free-form conversation.

3.2 Deterministic Core, AI at the Edge

Scheduling, math, gap detection → pure Python

Reasoning, explanation, negotiation → LLM via LangChain

The AI thinks.
The system decides.

3.3 Proactive > Reactive

Lumina should:

initiate nudges

warn about risks

suggest actions

Silence is a signal.

3.4 Negotiation Over Discipline

Missed goals are not failures.
They trigger renegotiation, not punishment.

4. Project Scope Strategy

This project has two layers:

Layer 1 — College MVP (time-boxed)

finishable in ~1–1.5 months

defensible in viva

demo-ready

Layer 2 — Personal Lumina (long-term)

habit negotiation

smart gap-filling

deeper autonomy

MCP integration later

The MVP is a slice of the full system, not a separate project.

5. Current Status

✅ uv environment initialized
✅ Data models (subjects, timetable_slots, attendance_logs) + bot state
✅ Alembic migrations applied to Neon Postgres
✅ FastAPI skeleton + API endpoints (risk report, gaps)
✅ Deterministic logic (attendance math, gap detection)
✅ Services layer + demo CLI + seed script
✅ Telegram bot (1-tap attendance logging + nudge-disciplined triggers)
✅ Explain agent (LangChain + Groq): /why + explain API, template fallback
✅ Timetable ingestion from photo (/scan): Groq vision → deterministic parse → confirm → DB
✅ Read-only Q&A (/ask): conversational answers over computed facts, with conversation memory
✅ Deployment — Render free blueprint (webhook mode + keep-alive), guide in README; GitHub push done
✅ Daily activity goals (/add DSA 4h): deterministic scheduling into free gaps (between-class gaps first, evening overflow), gap nudge suggests the scheduled activity
✅ Habit negotiation (Slice I, Phase 2 §10): minimum-viable-effort floors (/add DSA 4h min 1h), busy-day scaling to 50%, plans renegotiate automatically on timetable change
✅ Academic operations (Slice J): exams with countdown + classes-left-before-exam constraint, syllabus coverage (AHEAD/ON_TRACK/BEHIND), calendar ingestion (text + photo via vision), manual /edit of single slots, weekly digest (Sunday, once/week), CSV export

This is intentional.

This is intentional.

We build foundation → world model → intelligence → agent
(not the other way around)

6. High-Level Architecture
Telegram Bot
     ↓
Command / Trigger
     ↓
System Logic (Python)
     ↓
LangChain + Groq Agent (Reasoning)
     ↓
Action (Message / Email / Log)
     ↓
Database (State - Neon Postgres)


Key rule:

LangChain never talks directly to the database.

Decision authority belongs to deterministic logic.
Logic computes the viable options and constraints first.
The Agent reasons over these options (e.g. "which option is better for the user?").
The System executes the final chosen path.

7. Core System Domains (World Model)

Lumina reasons over four types of state.

7.1 Academic State

subjects

timetable

attendance records

attendance thresholds

syllabus metadata

7.2 Temporal State

current time

next class

free gaps between classes

daily rhythm

7.3 Personal Goal State (Phase 2)

goals (Japanese, DSA)

preferred effort

minimum viable effort

energy tags

7.4 Interaction State

last suggestion made

user response (done / skip / silent)

recent patterns

8. The Agent Model

Lumina is a task-oriented agent, not an open-ended chat agent.

Agent Loop
Observe → Reason → Act → Log → Repeat

What the Agent Does

decides whether an action is needed

chooses which action

explains why

What the Agent Does NOT Do

calculate attendance math

query the database

manage schedules directly

manage schedules directly

Those stay deterministic.

The flow is:
Logic computes options + constraints → Agent reasons/explains → System executes action.

9. College MVP Feature Set (Refined)
Implemented in MVP

Timetable ingestion (image → structured schedule, via Groq vision)

Calendar stored in DB

Attendance logging (1-tap Telegram inline buttons — make-or-break flow, see 17.1)

Attendance risk prediction (recovery-cliff insight is the centerpiece, see 17.2)

Smart Gap-Filler (MVP: gap detection + nudge — the differentiator, see 10)

“Should I attend?” reasoning agent

Proactive Telegram alerts (nudge-disciplined, see 17.3)

(Optional) Email draft generation

Explicitly Out of Scope (for now)

full habit orchestration

streak systems

MCP servers

local LLMs

offline mode

These remain architectural goals, not blockers.

10. Smart Gap-Filler (MVP Centerpiece)

Positioning: this is the differentiator. No existing product bridges attendance → study gaps. Attendance trackers (RollCall, Bunk It) know when you’re free but don’t suggest what to do; AI schedulers (Motion, Reclaim) aren’t attendance-aware and cost $20+/mo. Lumina closes that gap for free.

Idea

Instead of:

“Study Japanese at 5 PM”

Lumina does:

“You have a 50-minute gap before DBMS. Want to do Japanese now?”

MVP version (only this is needed)

detect idle gaps ≥ 30 minutes between classes

nudge once per gap, with one suggested goal (seeded: DSA, Japanese, revision)

1-tap response (do / skip) — no chat required

Slice H upgrades the suggestion: the user's own daily goals (e.g. /add DSA 4h) are deterministically scheduled into the free gaps (largest gap first, end-of-day overflow) and the nudge names the actual session — "DSA — 1h" — not a guess.

Phase 2

assign goals based on energy & time

renegotiate when schedules change

scale effort down when busy

This is not a habit tracker.

11. Role of LangChain

LangChain is used deliberately and minimally.

LangChain is used for:

decision reasoning

natural language explanation

negotiation phrasing

LangChain is NOT used for:

database access

scheduling logic

control flow

LangChain thinks. Python executes.

LLM Provider — Groq

Inference runs on Groq (LPU hardware, fast enough for proactive nudges; free tier sufficient for MVP).

Integration: langchain-groq (ChatGroq). LangChain remains the agent framework.

Model strategy:

llama-3.3-70b-versatile → “Should I attend?” reasoning + negotiation phrasing (temperature 0)

llama-3.1-8b-instant → cheap proactive nudges / alerts

qwen/qwen3.6-27b (vision) → timetable photo → structured schedule (live-verified, Slice F)

Auth: GROQ_API_KEY in .env

12. Technology Stack (Evolving)
Current

Python

uv for environment & dependency management

FastAPI

Telegram Bot API

SQL (Neon Postgres)

LangChain + langchain-groq (reasoning/explanation)

Groq API (LLM inference — see section 11 for model strategy)

Future (Optional)

MCP

Local SLMs

Web dashboard

Multi-agent coordination

13. Development Order (Important)

This project must be built in this order:

Infrastructure (done: uv)

Data models (timetable, attendance)

Slice A — attendance math: pure functions + tests (percentage, bunk allowance, recovery, risk tiers)

Slice B — gap detection: pure functions + tests

Slice C — services layer + FastAPI risk/gaps endpoints + seed script (first demoable slice)

Slice D — Telegram bot: 1-tap attendance logging + nudge-disciplined proactive alerts

Slice E — LangChain + Groq agent: explains options, never decides

Slice F — timetable ingestion from photo: vision extraction (qwen/qwen3.6-27b) → pure parser validates → inline-button confirmation → deterministic DB write

Slice G — read-only /ask assistant: conversation memory (conversation_messages), world-state rendering, deterministic digest fallback

Deployment — bot + API on Render free tier: FastAPI lifespan starts the bot in webhook mode, /healthz keep-alive via UptimeRobot; Neon + Groq stay managed ($0 total)

Slice H — daily activity goals: /add <name> <duration> → deterministic scheduling into free gaps (between-class gaps first, end-of-day overflow), /activities plan, gap nudge suggests the scheduled activity
Slice I — habit negotiation (Phase 2 §10, deterministic): minimum-viable-effort floors (/add DSA 4h min 1h), busy-day scaling (≥5 classes → 50%), negotiation down to the floor before reporting unscheduled; plans are computed on demand so any timetable change renegotiates
Slice J — academic operations: exams (/exam add <subject> <date> [label]) with countdown + classes-left-before-exam, syllabus coverage (/syllabus <subject> <covered>/<total>) folded into the risk picture, academic calendar ingestion (text + photo→vision→confirm), manual /edit of single timetable slots (upsert/del/clear), weekly digest (Sunday 19:00, once per week), CSV export (/export + API)

Habit orchestration (later: energy-aware goal selection beyond floors, multi-user)

Skipping steps leads to fake agents.

14. How to Work on This Project

Build slowly

Commit often

Prefer clarity over cleverness

Never let AI logic hide system behavior

Read docs/tradeoffs.md before changing anything: it documents every constraint the current code optimizes for (free tier, token budgets, nudge discipline, exact math, deterministic-first). A change that violates one of those invariants is a regression even if it "works".

This is a thinking system, not a demo.

15. Definition of Success (Personal)

Lumina is successful when:

you don’t plan manually

you don’t accidentally cross attendance limits

you study during gaps without thinking

Lumina fades into the background

The best version of Lumina is invisible.

16. Final Note to Future You

If you come back here feeling:

overwhelmed

tempted to rewrite everything

unsure why this exists

Remember:

you are learning how real AI systems are designed

not how to call APIs

not how to prompt LLMs

This skill compounds.

17. Product Principles (Non-Negotiables)

Designed in from the start, not patched on later.

17.1 One-tap data entry

Attendance logging must take under 3 seconds: Telegram inline buttons (✅ present / ❌ absent / cancelled) on a post-class reminder. If logging is slower than a dedicated app, Lumina loses.

17.2 Recovery-cliff centerpiece

The hero insight is the recovery cliff: “Skip one more class and you’ll need 6 straight classes to recover.” It is the screenshot-able, demo-able hook. Everything else is supporting detail.

17.3 Nudge discipline

max 1–2 proactive messages per day

never nudge during class time

never nudge after 21:00

silent mode (no nudges until asked)

A muted bot is a dead bot.

17.4 Deterministic-first explanations

The LLM (Groq) explains and phrases; it never computes and never decides. Output is templates + optional LLM gloss. If AI speech ever contradicts the math, trust is lost.

17.5 Honest scope

Lumina is a logistics optimizer, not a motivation engine. It finds time; it cannot create will. Success = no manual planning and never crossing attendance limits — not feeling motivated.

17.6 Free by design

Telegram + Groq free tier + Neon free tier. This is the moat against $20+/mo AI schedulers.