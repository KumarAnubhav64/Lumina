import base64
from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import date, time

from fastapi import FastAPI, HTTPException, Request, Response
from pydantic import BaseModel

from agents.assistant import answer_question
from agents.explainer import explain_attendance
from app.config import settings
from app.db import SessionLocal
from app.time import now as local_now
from app.time import today as local_today
from bot.formatting import clean_agent_text
from logic.attendance import attendance_snapshot
from logic.gaps import current_gap, find_gaps, next_class
from logic.recommend import recommend as recommend_commands
from logic.recommend import situation_text
from logic.vault import VAULT_ZIP_NAME, build_vault_zip
from models.academic import DayOfWeek, Subject
from models.idea import Idea
from services.activity_service import add_activity, list_activities, plan_for_day, remove_activity
from services.assistant_service import build_world_state
from services.attendance_service import counts_for_subject, find_subject, risk_report
from services.calendar_service import add_event as add_calendar_event
from services.calendar_service import list_events, remove_event
from services.coverage_service import list_coverage, set_coverage
from services.digest_service import build_weekly_digest
from services.exam_service import add_exam, list_exams, remove_exam
from services.recommend_service import build_situation
from services.export_service import attendance_csv_text
from services.idea_service import (
    OPEN,
    count_inbox_open,
    count_open,
    create_idea,
    delete_idea,
    folder_summary,
    get_idea,
    list_ideas,
    set_folder,
    set_tags,
    toggle_idea,
    update_idea,
)
from agents.inspire import inspire as inspire_ideas
from services.scan_service import ScanError, extract_timetable, match_subjects
from services.timetable_edit_service import delete_slot, list_slots, upsert_slot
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
    which keeps the free Render instance (and its 15-min trigger loop) awake.

    Also tells the truth about the fail-safe (redis-retry-plan §7.3):
    queue depth, cache backend, and when the drainer/trigger loop last ran.
    """
    from services.cache import get_cache
    from services.redis_backend import get_redis
    from services.retry_queue import RETRY_QUEUE_KEY, last_drain_unix

    cache_backend = get_cache().name  # "memory" by default (single instance)
    queue_backend = "memory"
    queue_depth = -1
    try:
        redis = get_redis()
        queue_backend = redis.name  # upstash | memory
        queue_depth = redis.zcard(RETRY_QUEUE_KEY)
    except Exception as exc:
        print(f"WARNING: healthz redis check failed: {exc}", flush=True)

    last_trigger = 0.0
    try:
        from bot.main import last_trigger_tick

        last_trigger = last_trigger_tick
    except Exception:
        pass
    return {
        "status": "ok",
        "queue_depth": queue_depth,
        "queue_backend": queue_backend,
        "cache_backend": cache_backend,
        "last_drain_unix": last_drain_unix,
        "last_trigger_unix": last_trigger,
    }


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

    # Redundant drainer (§7.1.6): webhook pushes are what keep the instance
    # awake, so they're a natural liveness source for the retry drainer too.
    # A 3-line free backup if the 20-s job queue ever stalls.
    try:
        from bot.main import drain_retry_queue

        await drain_retry_queue(_bot_app)
    except Exception as exc:
        print(f"WARNING: webhook retry drain failed: {exc}", flush=True)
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
    explanation = clean_agent_text(await explain_attendance(subject_name, snap))
    return {"subject": subject_name, "snapshot": snap_dict, "explanation": explanation}


class ScanRequest(BaseModel):
    image_base64: str


class AskRequest(BaseModel):
    question: str


class ActivityRequest(BaseModel):
    name: str
    minutes_per_day: int


class ExamRequest(BaseModel):
    subject: str
    date: date
    label: str | None = None


class CalendarEventRequest(BaseModel):
    date: date
    title: str
    kind: str = "AUTO"


class SyllabusRequest(BaseModel):
    subject: str
    covered: int
    total: int


class SlotRequest(BaseModel):
    day: str
    start: str
    end: str
    subject: str
    room: str | None = None
    is_lab: bool = False


class IdeaRequest(BaseModel):
    content: str
    photo_file_id: str | None = None
    tags: list[str] | None = None
    folder: str | None = None
    chat_id: int | None = None


class IdeaUpdateRequest(BaseModel):
    content: str | None = None
    status: str | None = None
    tags: list[str] | None = None
    folder: str | None = None  # '' moves the idea back to Inbox; None leaves it untouched


class InspireRequest(BaseModel):
    topic: str | None = None
    tag: str | None = None
    chat_id: int | None = None


def _api_chat_id(chat_id: int | None) -> int:
    """Single-user MVP: default to the allowlisted user when omitted."""
    if chat_id is not None:
        return chat_id
    if settings.ALLOWED_CHAT_IDS:
        return settings.ALLOWED_CHAT_IDS[0]
    return 1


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
        world_state = build_world_state(db, local_now().time())
    answer = clean_agent_text(await answer_question(question, world_state))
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
        # Snapshot inside the session — commit expires ORM attributes.
        result = {"name": activity.name, "minutes_per_day": activity.minutes_per_day}
    return result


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

    `date_str` must be YYYY-MM-DD (defaults to today, user timezone).
    """
    try:
        day = date.fromisoformat(date_str) if date_str else local_today()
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


@app.get("/api/attendance/export")
def attendance_export():
    """Full attendance history as a CSV file."""
    with SessionLocal() as db:
        csv_text = attendance_csv_text(db)
    return Response(
        content=csv_text,
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="lumina_attendance.csv"'},
    )


@app.get("/api/exams")
def exams_list():
    """Exams with deterministic countdowns (days + classes left)."""
    with SessionLocal() as db:
        exams = list_exams(db)
    return {"exams": [asdict(e) for e in exams]}


@app.post("/api/exams")
def exams_create(request: ExamRequest):
    """Add an exam: {"subject": "DBMS", "date": "2026-11-10", "label": "Endsem"}."""
    with SessionLocal() as db:
        try:
            exam = add_exam(db, request.subject, request.date, request.label)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        # Snapshot inside the session — commit expires ORM attributes.
        result = {
            "subject": exam.subject.name,
            "exam_date": exam.exam_date.isoformat(),
            "label": exam.label,
        }
    return result


@app.delete("/api/exams/{subject}")
def exams_delete(subject: str):
    """Remove an exam by subject (first match)."""
    with SessionLocal() as db:
        removed = remove_exam(db, subject)
    if not removed:
        raise HTTPException(status_code=404, detail=f"No exam found for '{subject}'")
    return {"deleted": subject}


@app.get("/api/calendar/events")
def calendar_events_list(include_past: bool = False, limit: int = 30):
    """Academic calendar events (upcoming by default)."""
    with SessionLocal() as db:
        events = list_events(db, include_past=include_past, limit=limit)
    return {
        "events": [
            {"date": e.event_date.isoformat(), "title": e.title, "kind": e.kind}
            for e in events
        ]
    }


@app.post("/api/calendar/events")
def calendar_events_create(request: CalendarEventRequest):
    """Add an event: {"date": "2026-08-15", "title": "Independence Day"}."""
    with SessionLocal() as db:
        try:
            event = add_calendar_event(db, request.date, request.title, request.kind)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        # Snapshot inside the session — commit expires ORM attributes.
        result = {
            "date": event.event_date.isoformat(),
            "title": event.title,
            "kind": event.kind,
        }
    return result


@app.delete("/api/calendar/events")
def calendar_events_delete(event_date: date, title: str | None = None):
    """Remove an event by date (optionally matching a title)."""
    with SessionLocal() as db:
        removed = remove_event(db, event_date, title)
    if not removed:
        raise HTTPException(status_code=404, detail=f"No event on {event_date.isoformat()}.")
    return {"deleted": event_date.isoformat()}


@app.get("/api/syllabus")
def syllabus_list():
    """Syllabus coverage for all subjects."""
    with SessionLocal() as db:
        rows = list_coverage(db)
        # Snapshot inside the session — subject is detached once it closes.
        payload = [
            {
                "code": subject.code,
                "name": subject.name,
                "covered": snap.covered,
                "total": snap.total,
                "percentage": snap.percentage,
                "status": snap.status,
            }
            for subject, snap in rows
        ]
    return {"subjects": payload}


@app.post("/api/syllabus")
def syllabus_set(request: SyllabusRequest):
    """Set coverage: {"subject": "DBMS", "covered": 18, "total": 25}."""
    with SessionLocal() as db:
        try:
            subject, snapshot = set_coverage(db, request.subject, request.covered, request.total)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        # Snapshot inside the session — commit expires ORM attributes.
        result = {
            "name": subject.name,
            "covered": snapshot.covered,
            "total": snapshot.total,
            "percentage": snapshot.percentage,
            "status": snapshot.status,
        }
    return result


@app.get("/api/timetable/slots")
def timetable_slots_list():
    """The full weekly timetable (manual /edit view)."""
    with SessionLocal() as db:
        slots = list_slots(db)
        # Snapshot inside the session — slot.subject is a lazy relationship
        # that raises DetachedInstanceError once the session closes.
        payload = [
            {
                "day": s.day_of_week.value,
                "start": s.start_time.isoformat(),
                "end": s.end_time.isoformat(),
                "subject": s.subject.name,
                "code": s.subject.code,
                "room": s.room_number,
                "is_lab": s.is_lab,
            }
            for s in slots
        ]
    return {"slots": payload}


@app.post("/api/timetable/slots")
def timetable_slots_create(request: SlotRequest):
    """Upsert a slot: {"day": "MONDAY", "start": "09:00", "end": "09:55",
    "subject": "DBMS", "room": "R-101"} — replaces the slot at (day, start)."""
    try:
        day = DayOfWeek[request.day.strip().upper()]
        start = time.fromisoformat(request.start)
        end = time.fromisoformat(request.end)
    except (KeyError, ValueError):
        raise HTTPException(status_code=400, detail="day must be MONDAY..SUNDAY; start/end as HH:MM")
    with SessionLocal() as db:
        try:
            slot = upsert_slot(
                db, day, start, end, request.subject, room=request.room, is_lab=request.is_lab
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        # Snapshot inside the session — commit expires ORM attributes.
        result = {
            "day": day.value,
            "start": start.isoformat(),
            "end": end.isoformat(),
            "subject": slot.subject.name,
        }
    return result


@app.delete("/api/timetable/slots")
def timetable_slots_delete(day: str, start: str):
    """Delete the slot at (day, start): e.g. ?day=MONDAY&start=09:00."""
    try:
        parsed_day = DayOfWeek[day.strip().upper()]
        parsed_start = time.fromisoformat(start)
    except (KeyError, ValueError):
        raise HTTPException(status_code=400, detail="day must be MONDAY..SUNDAY; start as HH:MM")
    with SessionLocal() as db:
        removed = delete_slot(db, parsed_day, parsed_start)
    if not removed:
        raise HTTPException(status_code=404, detail=f"No slot at {day} {start}.")
    return {"deleted": f"{day} {start}"}


@app.get("/api/digest/weekly")
def weekly_digest():
    """The deterministic week-in-review (what the Sunday digest sends)."""
    with SessionLocal() as db:
        digest = build_weekly_digest(db)
    return {
        "week_start": digest.week_start.isoformat(),
        "week_end": digest.week_end.isoformat(),
        "subjects": [asdict(s) for s in digest.subjects],
        "risk": [asdict(s) for s in digest.risk],
        "next_week_total": digest.next_week_total,
        "next_week_busiest": digest.next_week_busiest,
        "upcoming_events": [
            {"date": e.event_date.isoformat(), "title": e.title, "kind": e.kind}
            for e in digest.upcoming_events
        ],
    }


# --- idea inbox (/api/ideas · /api/inspire) ------------------------------


@app.get("/api/ideas")
def ideas_list(
    chat_id: int | None = None,
    status: str | None = None,
    tag: str | None = None,
    folder: str | None = None,
):
    """The idea inbox — open first, then newest. `tag` filters by a hashtag,
    `folder` by a nested path ('' = Inbox)."""
    with SessionLocal() as db:
        rows = list_ideas(db, _api_chat_id(chat_id), status=status, tag=tag, folder=folder)
        # Snapshot inside the session — scalar attributes expire on close.
        payload = [
            {
                "id": i.id,
                "content": i.content,
                "photo_file_id": i.photo_file_id,
                "tags": list(i.tags or []),
                "folder": i.folder or "",
                "status": i.status,
                "created_at": i.created_at.isoformat(),
                "updated_at": i.updated_at.isoformat(),
            }
            for i in rows
        ]
    return {"ideas": payload}


@app.get("/api/ideas/folders")
def ideas_folders(chat_id: int | None = None):
    """The folder tree for the brain, flat — nested by path."""
    with SessionLocal() as db:
        summary = folder_summary(db, _api_chat_id(chat_id))
        inbox_open = count_inbox_open(db, _api_chat_id(chat_id))
    return {
        "folders": [
            {"path": path, "open": open_count, "done": done_count}
            for path, (open_count, done_count) in summary.items()
        ],
        "inbox_open": inbox_open,
    }


@app.post("/api/ideas")
def ideas_create(request: IdeaRequest):
    """Save an idea: {"content": "Build a pomodoro bot #project", "photo_file_id": "..."}.

    Tags auto-extract from #hashtags in the content; an explicit `tags` list
    overrides them (e.g. for photo-only ideas)."""
    with SessionLocal() as db:
        try:
            idea = create_idea(
                db,
                _api_chat_id(request.chat_id),
                request.content,
                request.photo_file_id,
                folder=request.folder,
            )
            if request.tags is not None:
                idea = set_tags(
                    db, _api_chat_id(request.chat_id), idea.id, request.tags
                )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        # Snapshot inside the session — commit expires ORM attributes.
        result = {
            "id": idea.id,
            "content": idea.content,
            "photo_file_id": idea.photo_file_id,
            "tags": list(idea.tags or []),
            "folder": idea.folder or "",
            "status": idea.status,
        }
    return result


@app.get("/api/ideas/vault")
def ideas_vault(chat_id: int | None = None):
    """The whole brain as an Obsidian vault ZIP — one .md note per idea at
    its folder path, with frontmatter and [[wiki-links]] (/vault)."""
    with SessionLocal() as db:
        rows = list_ideas(db, _api_chat_id(chat_id))
        # Snapshot inside the session — scalar attributes expire on close.
        ideas = [
            Idea(
                id=i.id,
                chat_id=i.chat_id,
                content=i.content,
                photo_file_id=i.photo_file_id,
                tags=list(i.tags or []),
                folder=i.folder or "",
                status=i.status,
                created_at=i.created_at,
            )
            for i in rows
        ]
    if not ideas:
        raise HTTPException(status_code=404, detail="No ideas yet — nothing to vault.")
    data = build_vault_zip(ideas, generated_at=local_now().strftime("%Y-%m-%d %H:%M"))
    return Response(
        content=data,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{VAULT_ZIP_NAME}"'},
    )


@app.get("/api/ideas/{idea_id}")
def ideas_get(idea_id: int, chat_id: int | None = None):
    """One idea by id."""
    with SessionLocal() as db:
        idea = get_idea(db, _api_chat_id(chat_id), idea_id)
        if idea is None:
            raise HTTPException(status_code=404, detail=f"No idea #{idea_id}.")
        # Snapshot inside the session — commit expires ORM attributes.
        payload = {
            "id": idea.id,
            "content": idea.content,
            "photo_file_id": idea.photo_file_id,
            "tags": list(idea.tags or []),
            "folder": idea.folder or "",
            "status": idea.status,
            "created_at": idea.created_at.isoformat(),
        }
    return payload


@app.patch("/api/ideas/{idea_id}")
def ideas_update(idea_id: int, request: IdeaUpdateRequest, chat_id: int | None = None):
    """Edit an idea's text, status, and/or tags."""
    with SessionLocal() as db:
        try:
            idea = update_idea(
                db, _api_chat_id(chat_id), idea_id,
                content=request.content, status=request.status,
            )
            if request.tags is not None and idea is not None:
                idea = set_tags(db, _api_chat_id(chat_id), idea_id, request.tags)
            if request.folder is not None and idea is not None:
                idea = set_folder(db, _api_chat_id(chat_id), idea_id, request.folder)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        if idea is None:
            raise HTTPException(status_code=404, detail=f"No idea #{idea_id}.")
        # Snapshot inside the session — commit expires ORM attributes.
        result = {
            "id": idea.id,
            "content": idea.content,
            "tags": list(idea.tags or []),
            "folder": idea.folder or "",
            "status": idea.status,
        }
    return result


@app.delete("/api/ideas/{idea_id}")
def ideas_delete(idea_id: int, chat_id: int | None = None):
    """Delete an idea."""
    with SessionLocal() as db:
        removed = delete_idea(db, _api_chat_id(chat_id), idea_id)
    if not removed:
        raise HTTPException(status_code=404, detail=f"No idea #{idea_id}.")
    return {"deleted": idea_id}


@app.post("/api/inspire")
async def api_inspire(request: InspireRequest):
    """Brainstorm: chunk open ideas (optionally only `tag`'s) and/or a topic."""
    with SessionLocal() as db:
        rows = list_ideas(db, _api_chat_id(request.chat_id), tag=request.tag)
        open_count = count_open(db, _api_chat_id(request.chat_id))
    text = clean_agent_text(await inspire_ideas(rows, request.topic, request.tag))
    return {"text": text, "open_ideas": open_count}


@app.get("/api/recommend")
def api_recommend(chat_id: int | None = None):
    """The deterministic command recommender: the best commands for right
    now, ranked, with reasons (no LLM — the agent phrasing is a bot feature)."""
    from bot.triggers import silent_mode

    with SessionLocal() as db:
        situation = build_situation(db, _api_chat_id(chat_id), silent=silent_mode(db))
    suggestions = recommend_commands(situation)
    return {
        "situation": situation_text(situation),
        "suggestions": [
            {"command": s.command, "reason": s.reason, "priority": s.priority}
            for s in suggestions
        ],
    }


@app.get("/api/timetable/gaps")
def timetable_gaps(date_str: str | None = None):
    """A day's slots and free gaps, plus current status (defaults to today).

    `date_str` must be YYYY-MM-DD.
    """
    try:
        day = date.fromisoformat(date_str) if date_str else local_today()
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date, expected YYYY-MM-DD")

    with SessionLocal() as db:
        entries = entries_for_date(db, day)

    slots = slots_for_entries(entries)
    now = local_now().time()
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
