import base64
from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import date, datetime

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel

from agents.assistant import answer_question
from agents.explainer import explain_attendance
from app.config import settings
from app.db import SessionLocal
from logic.attendance import attendance_snapshot
from logic.gaps import current_gap, find_gaps, next_class
from models.academic import Subject
from services.activity_service import add_activity, list_activities, plan_for_day, remove_activity
from services.assistant_service import build_world_state
from services.attendance_service import counts_for_subject, find_subject, risk_report
from services.scan_service import ScanError, extract_timetable, match_subjects
from services.timetable_service import entries_for_date, slots_for_entries

_bot_app = None  # PTB Application started by the lifespan when webhook mode is on


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Deployed mode: start the bot and point Telegram's webhook at this app.

    Only when PUBLIC_WEBHOOK_URL is set (Render). Without it the API runs
    botless, and local polling (`python -m bot.main`) is unaffected.
    """
    global _bot_app
    if settings.TELEGRAM_BOT_TOKEN and settings.PUBLIC_WEBHOOK_URL:
        from bot.main import build_app, start_webhook, stop_webhook

        _bot_app = build_app()
        try:
            await start_webhook(_bot_app)
            print(f"Bot webhook registered at {settings.PUBLIC_WEBHOOK_URL}", flush=True)
        except Exception as exc:
            # Transient Telegram/network failure — keep the API up (botless)
            # rather than crash-looping the free instance.
            print(f"WARNING: bot webhook registration failed ({exc}); API running botless", flush=True)
            await stop_webhook(_bot_app)
            _bot_app = None
    yield
    if _bot_app is not None:
        await stop_webhook(_bot_app)
        _bot_app = None


app = FastAPI(title="Lumina", lifespan=lifespan)


@app.get("/")
def health():
    return {"status": "Lumina core online"}


@app.get("/healthz")
def healthz():
    """Keep-alive endpoint — UptimeRobot pings this every 5 min on the free tier,
    which keeps the free Render instance (and its 5-min trigger loop) awake."""
    return {"status": "ok"}


@app.post(settings.WEBHOOK_PATH)
async def telegram_webhook(request: Request):
    """Telegram pushes bot updates here in deployed (webhook) mode.

    Validates the secret-token header, then hands the update to the PTB
    application. Returns 200 even if processing fails so Telegram doesn't
    retry-spam an unattended bot.
    """
    if _bot_app is None:
        raise HTTPException(status_code=404, detail="bot webhook not configured")
    if request.headers.get("X-Telegram-Bot-Api-Secret-Token") != settings.WEBHOOK_SECRET:
        raise HTTPException(status_code=403, detail="bad secret token")
    from telegram import Update

    update = Update.de_json(await request.json(), _bot_app.bot)
    try:
        await _bot_app.process_update(update)
    except Exception as exc:
        print(f"ERROR processing update: {exc}", flush=True)
    return {"ok": True}


@app.get("/api/attendance/risk")
def attendance_risk():
    """Per-subject attendance snapshot with risk tier (the recovery-cliff report)."""
    with SessionLocal() as db:
        subjects = risk_report(db)
    return {"subjects": [asdict(s) for s in subjects]}


@app.get("/api/attendance/explain")
async def attendance_explain(subject: str):
    """LLM explanation of whether to attend a subject (Slice E).

    `subject` is a name or code (case-insensitive). Falls back to a
    deterministic template when GROQ_API_KEY is not set.
    """
    with SessionLocal() as db:
        match = find_subject(db, subject)
        if match is None:
            raise HTTPException(status_code=404, detail=f"Unknown subject: {subject}")
        present, held = counts_for_subject(db, match)
        if held == 0:
            raise HTTPException(status_code=404, detail=f"No attendance data for {match.name}")
        snap = attendance_snapshot(present, held, target=match.target_attendance_percentage)
        snap_dict = asdict(snap)
        subject_name = match.name
    explanation = await explain_attendance(subject_name, snap)
    return {"subject": subject_name, "snapshot": snap_dict, "explanation": explanation}


class ScanRequest(BaseModel):
    image_base64: str


class AskRequest(BaseModel):
    question: str


class ActivityRequest(BaseModel):
    name: str
    minutes_per_day: int


@app.post("/api/timetable/scan")
def timetable_scan(request: ScanRequest):
    """Preview a timetable photo scan (Slice F) — vision extraction, no write.

    Body: {"image_base64": "<base64-encoded image>"}. Returns what the model
    read; use the bot's Apply button to write it to the database.
    """
    try:
        image_bytes = base64.b64decode(request.image_base64, validate=True)
    except Exception:
        raise HTTPException(status_code=400, detail="image_base64 must be valid base64")
    try:
        parsed = extract_timetable(image_bytes)
    except ScanError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    with SessionLocal() as db:
        preview = match_subjects(db, parsed)
    return {
        "subjects": [{"code": s.code, "name": s.name} for s in parsed.subjects],
        "slots": [
            {
                "day": s.day,
                "subject": s.subject,
                "code": s.code,
                "start": s.start.isoformat(),
                "end": s.end.isoformat(),
                "room": s.room,
                "lab": s.is_lab,
            }
            for s in parsed.slots
        ],
        "new_subjects": list(preview.new_subjects),
        "existing_slots": preview.existing_slots,
    }


@app.post("/api/ask")
async def api_ask(request: AskRequest):
    """Read-only Q&A (Slice G).

    Stateless: answers from the computed world state, no conversation
    memory is stored and nothing is ever written.
    """
    question = request.question.strip()
    if not question:
        raise HTTPException(status_code=400, detail="question must not be empty")
    with SessionLocal() as db:
        world_state = build_world_state(db, datetime.now().time())
    answer = await answer_question(question, world_state)
    return {"question": question, "answer": answer}


@app.get("/api/activities")
def activities_list():
    """Daily activity goals (Slice H)."""
    with SessionLocal() as db:
        return {
            "activities": [
                {"name": a.name, "minutes_per_day": a.minutes_per_day} for a in list_activities(db)
            ]
        }


@app.post("/api/activities")
def activities_create(request: ActivityRequest):
    """Add a daily goal, e.g. {"name": "DSA", "minutes_per_day": 240}."""
    with SessionLocal() as db:
        try:
            activity = add_activity(db, request.name, request.minutes_per_day)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        return {"name": activity.name, "minutes_per_day": activity.minutes_per_day}


@app.delete("/api/activities/{name}")
def activities_delete(name: str):
    """Delete a daily goal."""
    with SessionLocal() as db:
        if not remove_activity(db, name):
            raise HTTPException(status_code=404, detail=f"No daily goal named '{name}'")
    return {"deleted": name}


@app.get("/api/activities/plan")
def activities_plan(date_str: str | None = None):
    """Today's deterministic plan: activities scheduled into free gaps.

    `date_str` must be YYYY-MM-DD (defaults to today).
    """
    try:
        day = date.fromisoformat(date_str) if date_str else date.today()
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date, expected YYYY-MM-DD")
    with SessionLocal() as db:
        plan = plan_for_day(db, day)
    return {
        "date": day.isoformat(),
        "sessions": [
            {
                "activity": s.activity,
                "start": s.start.isoformat(),
                "end": s.end.isoformat(),
                "minutes": s.minutes,
            }
            for s in plan.sessions
        ],
        "unscheduled": [{"activity": n, "minutes": m} for n, m in plan.unscheduled],
    }


@app.get("/api/timetable/gaps")
def timetable_gaps(date_str: str | None = None):
    """A day's slots and free gaps, plus current status (defaults to today).

    `date_str` must be YYYY-MM-DD.
    """
    try:
        day = date.fromisoformat(date_str) if date_str else date.today()
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date, expected YYYY-MM-DD")

    with SessionLocal() as db:
        entries = entries_for_date(db, day)

    slots = slots_for_entries(entries)
    now = datetime.now().time()
    current = current_gap(slots, now)
    upcoming = next_class(slots, now)
    return {
        "date": day.isoformat(),
        "now": now.isoformat(),
        "entries": [asdict(e) for e in entries],
        "gaps": [asdict(g) for g in find_gaps(slots)],
        "current_gap": asdict(current) if current else None,
        "next_class": asdict(upcoming) if upcoming else None,
    }
