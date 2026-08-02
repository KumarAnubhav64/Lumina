"""Telegram handlers: commands + inline-button callbacks (1-tap logging).

Thin layer: parses updates, calls services/logic, replies. No business
rules beyond the allowlist.
"""

from __future__ import annotations

from datetime import date, datetime

from telegram import Update
from telegram.ext import ContextTypes

from agents.explainer import explain_attendance
from app.config import settings
from app.db import SessionLocal
from bot import messages
from bot.triggers import set_silent_mode, silent_mode
from logic.attendance import attendance_snapshot
from logic.gaps import current_class, current_gap, find_gaps, next_class
from models.academic import AttendanceLog, AttendanceStatus, Subject
from services.attendance_service import counts_for_subject, risk_report
from services.timetable_service import (
    TimetableEntry,
    entries_for_date,
    slots_for_entries,
)


async def _authorized(update: Update) -> bool:
    user_id = update.effective_user.id if update.effective_user else None
    if settings.ALLOWED_CHAT_IDS and user_id in settings.ALLOWED_CHAT_IDS:
        return True
    await update.effective_message.reply_text(
        "This is a personal bot — your account isn't on the allowlist."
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
    slots = slots_for_entries(entries)
    cls = current_class(slots, now)
    gap = current_gap(slots, now)
    nxt = next_class(slots, now)
    in_class = _entry_for(entries, cls) if cls else None
    upcoming = _entry_for(entries, nxt) if nxt else None
    await update.effective_message.reply_text(
        messages.day_status_text(entries, find_gaps(slots), now, in_class, gap, upcoming)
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
        subjects = db.query(Subject).all()
        subject = next(
            (
                s
                for s in subjects
                if s.name.lower() == arg.lower() or s.code.lower() == arg.lower()
            ),
            None,
        )
        if subject is None:
            names = ", ".join(s.name for s in subjects)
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


async def _handle_gap_callback(query, data: str) -> None:
    parts = data.split(":")
    if len(parts) != 4:
        return
    _prefix, day_str, start_str, action = parts
    if action == "DO":
        await query.edit_message_text("Nice — go get it! 💪")
    else:
        await query.edit_message_text("Skipped. I'll catch you at the next gap.")


def _entry_for(entries, slot) -> TimetableEntry | None:
    """Map a logic TimeSlot back to its TimetableEntry (for subject names)."""
    if slot is None:
        return None
    return next((e for e in entries if e.start == slot.start and e.end == slot.end), None)
