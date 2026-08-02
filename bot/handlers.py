"""Telegram handlers: commands + inline-button callbacks (1-tap logging).

Thin layer: parses updates, calls services/logic, replies. No business
rules beyond the allowlist.
"""

from __future__ import annotations

import re
from datetime import date, datetime

from telegram import Update
from telegram.ext import ContextTypes

from agents.assistant import answer_question
from agents.explainer import explain_attendance
from app.config import settings
from app.db import SessionLocal
from bot import messages, scan_flow
from bot.triggers import set_silent_mode, silent_mode
from logic.attendance import attendance_snapshot
from logic.gaps import current_class, current_gap, find_gaps, next_class
from models.academic import AttendanceLog, AttendanceStatus, Subject
from services.assistant_service import add_message, build_world_state, recent_messages
from services.activity_service import (
    add_activity as create_activity,
    list_activities,
    plan_for_day,
    remove_activity as delete_activity,
)
from services.attendance_service import counts_for_subject, find_subject, risk_report
from services.scan_service import ScanError, apply_timetable, extract_timetable, match_subjects
from services.timetable_service import (
    TimetableEntry,
    entries_for_date,
    entry_for_slot,
    slots_for_entries,
)


async def _authorized(update: Update) -> bool:
    user_id = update.effective_user.id if update.effective_user else None
    if settings.ALLOWED_CHAT_IDS and user_id in settings.ALLOWED_CHAT_IDS:
        return True
    await update.effective_message.reply_text(
        "This is a personal bot — your account isn't on the allowlist.\n"
        f"Your user id is {user_id} — add it to ALLOWED_CHAT_IDS in .env."
    )
    return False


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await _authorized(update):
        return
    await update.effective_message.reply_text(messages.WELCOME_TEXT)


async def report(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await _authorized(update):
        return
    with SessionLocal() as db:
        subjects = risk_report(db)
    await update.effective_message.reply_text(messages.report_text(subjects))


async def status(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await _authorized(update):
        return
    today = date.today()
    now = datetime.now().time()
    with SessionLocal() as db:
        entries = entries_for_date(db, today)
        plan = plan_for_day(db, today)
    slots = slots_for_entries(entries)
    cls = current_class(slots, now)
    gap = current_gap(slots, now)
    nxt = next_class(slots, now)
    in_class = entry_for_slot(entries, cls) if cls else None
    upcoming = entry_for_slot(entries, nxt) if nxt else None
    await update.effective_message.reply_text(
        messages.day_status_text(entries, find_gaps(slots), now, in_class, gap, upcoming, plan)
    )


async def silent(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await _authorized(update):
        return
    arg = (context.args[0] if context.args else "").lower()
    with SessionLocal() as db:
        if arg == "on":
            set_silent_mode(db, True)
            reply = "🔕 Nudges paused until you say /silent off."
        elif arg == "off":
            set_silent_mode(db, False)
            reply = "🔔 Nudges resumed."
        else:
            reply = f"Silent mode is currently {'ON' if silent_mode(db) else 'OFF'}. Use /silent on|off."
    await update.effective_message.reply_text(reply)


async def ask(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Slice G: read-only Q&A over computed facts, with conversation memory.

    The LLM only reasons over the rendered world state (attendance,
    timetable, gaps) — it never writes anything. Falls back to a
    deterministic digest without GROQ_API_KEY.
    """
    if not await _authorized(update):
        return
    chat_id = update.effective_chat.id
    question = " ".join(context.args).strip()
    if not question:
        await update.effective_message.reply_text(
            "Usage: /ask <question>\n"
            "E.g. /ask which subject can I safely skip this week?\n"
            "I'm read-only — I answer from computed facts, I never change anything."
        )
        return
    now = datetime.now().time()
    with SessionLocal() as db:
        world_state = build_world_state(db, now)
        history = recent_messages(db, chat_id)
        add_message(db, chat_id, "human", question)
    answer = await answer_question(question, world_state, history)
    with SessionLocal() as db:
        add_message(db, chat_id, "assistant", answer)
    await update.effective_message.reply_text(answer)


async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Abort a pending /scan flow."""
    if not await _authorized(update):
        return
    scan_flow.cancel(update.effective_chat.id)
    await update.effective_message.reply_text(messages.scan_cancelled_text())


async def scan(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Slice F: import the weekly timetable from a photo.

    /scan → bot asks for a photo → vision model extracts it → user confirms
    with inline buttons before anything is written.
    """
    if not await _authorized(update):
        return
    scan_flow.begin(update.effective_chat.id)
    await update.effective_message.reply_text(messages.scan_instructions_text())


async def handle_photo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Process a photo only when a /scan flow is awaiting one."""
    if not await _authorized(update):
        return
    chat_id = update.effective_chat.id
    if not scan_flow.awaiting_photo(chat_id):
        return  # not in a scan flow — ignore the photo
    scan_flow.photo_received(chat_id)

    photo = update.message.photo[-1]  # largest size
    file = await context.bot.get_file(photo.file_id)
    image_bytes = bytes(await file.download_as_bytearray())
    try:
        parsed = extract_timetable(image_bytes)
    except ScanError as exc:
        scan_flow.retry(chat_id)
        await update.effective_message.reply_text(
            messages.scan_failed_text(str(exc)) + "\n\nSend another photo, or /cancel."
        )
        return
    with SessionLocal() as db:
        preview = match_subjects(db, parsed)
    scan_flow.store(chat_id, parsed, preview)
    await update.effective_message.reply_text(
        messages.scan_preview_text(parsed, preview),
        reply_markup=messages.scan_preview_markup(),
    )


_DURATION_RE = re.compile(r"^(\d+)(h|hr|hrs|min|m)?$", re.IGNORECASE)


def _parse_duration(raw: str) -> int | None:
    """Parse '4h' → 240, '30min'/'30m' → 30, '90' → 90; None on garbage."""
    match = _DURATION_RE.match(raw.strip().lower())
    if match is None:
        return None
    value, unit = int(match.group(1)), (match.group(2) or "")
    if unit in ("h", "hr", "hrs"):
        return value * 60
    return value  # bare minutes, 'min', or 'm'


async def add_activity(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Slice H: add a daily goal — /add DSA 4h, /add Japanese 30min."""
    if not await _authorized(update):
        return
    if not context.args:
        await update.effective_message.reply_text(messages.activity_usage_text())
        return
    *name_parts, duration_raw = context.args
    minutes = _parse_duration(duration_raw)
    if minutes is None or not name_parts:
        await update.effective_message.reply_text(messages.activity_usage_text())
        return
    name = " ".join(name_parts).strip()
    with SessionLocal() as db:
        try:
            activity = create_activity(db, name, minutes)
        except ValueError as exc:
            await update.effective_message.reply_text(str(exc))
            return
        plan = plan_for_day(db, date.today())
    await update.effective_message.reply_text(
        messages.activity_added_text(activity.name, activity.minutes_per_day)
        + "\n\n"
        + messages.activity_plan_text(plan)
    )


async def activities(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Slice H: list daily goals + today's plan."""
    if not await _authorized(update):
        return
    with SessionLocal() as db:
        goals = list_activities(db)
        plan = plan_for_day(db, date.today())
    await update.effective_message.reply_text(
        messages.activity_list_text(goals) + "\n\n" + messages.activity_plan_text(plan)
    )


async def remove_activity(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Slice H: delete a daily goal — /remove DSA."""
    if not await _authorized(update):
        return
    name = " ".join(context.args).strip()
    if not name:
        await update.effective_message.reply_text("Usage: /remove <name> — e.g. /remove DSA")
        return
    with SessionLocal() as db:
        removed = delete_activity(db, name)
    await update.effective_message.reply_text(
        messages.activity_removed_text(name) if removed else f"No daily goal named '{name}'."
    )


async def why(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """LLM explanation of whether to attend a subject (Slice E).

    Falls back to a deterministic template when GROQ_API_KEY is not set.
    """
    if not await _authorized(update):
        return
    arg = (context.args[0] if context.args else "").strip()
    if not arg:
        await update.effective_message.reply_text("Usage: /why <subject name or code>\nE.g. /why DBMS")
        return
    with SessionLocal() as db:
        subject = find_subject(db, arg)
        if subject is None:
            names = ", ".join(s.name for s in db.query(Subject).all())
            await update.effective_message.reply_text(f"No subject matching '{arg}'. Known: {names}")
            return
        present, held = counts_for_subject(db, subject)
        if held == 0:
            await update.effective_message.reply_text(f"No attendance data for {subject.name} yet.")
            return
        snap = attendance_snapshot(present, held, target=subject.target_attendance_percentage)
        subject_name = subject.name
    explanation = await explain_attendance(subject_name, snap)
    await update.effective_message.reply_text(explanation)


async def handle_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    user_id = update.effective_user.id if update.effective_user else None
    if settings.ALLOWED_CHAT_IDS and user_id not in settings.ALLOWED_CHAT_IDS:
        await query.answer("Not authorized")
        return

    data = query.data or ""
    await query.answer()
    if data.startswith("log:"):
        await _handle_log_callback(query, data)
    elif data.startswith("gap:"):
        await _handle_gap_callback(query, data)
    elif data.startswith("scan:"):
        await _handle_scan_callback(query, data)


async def _handle_log_callback(query, data: str) -> None:
    parts = data.split(":")
    if len(parts) != 4:
        return  # stale or malformed callback — ignore silently
    _prefix, code, day_str, status_str = parts
    day = date.fromisoformat(day_str)
    with SessionLocal() as db:
        subject = db.query(Subject).filter_by(code=code).first()
        if subject is None:
            await query.edit_message_text("Unknown subject — please reseed.")
            return
        existing = (
            db.query(AttendanceLog)
            .filter_by(subject_id=subject.id, date=day)
            .first()
        )
        if existing is not None:
            await query.edit_message_text(f"Already logged {subject.name} on {day}. Nice!")
            return
        db.add(
            AttendanceLog(
                subject_id=subject.id,
                date=day,
                status=AttendanceStatus[status_str],
            )
        )
        db.commit()
        subject_name = subject.name
    await query.edit_message_text(f"Logged: {subject_name} on {day} → {status_str.title()}. ✅")


async def _handle_scan_callback(query, data: str) -> None:
    chat_id = query.message.chat.id
    action = data.split(":", 1)[1] if ":" in data else ""
    if action == "apply":
        pending = scan_flow.take(chat_id)
        if pending is None:
            await query.edit_message_text("This scan has expired — run /scan again.")
            return
        with SessionLocal() as db:
            result = apply_timetable(db, pending.parsed)
        await query.edit_message_text(messages.scan_applied_text(result, pending.parsed))
    elif action == "retry":
        scan_flow.retry(chat_id)
        await query.edit_message_text(messages.scan_instructions_text())
    else:  # cancel
        scan_flow.cancel(chat_id)
        await query.edit_message_text(messages.scan_cancelled_text())


async def _handle_gap_callback(query, data: str) -> None:
    parts = data.split(":")
    if len(parts) != 4:
        return
    _prefix, day_str, start_str, action = parts
    if action == "DO":
        await query.edit_message_text("Nice — go get it! 💪")
    else:
        await query.edit_message_text("Skipped. I'll catch you at the next gap.")



