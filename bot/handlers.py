"""Telegram handlers: commands + inline-button callbacks (1-tap logging).

Thin layer: parses updates, calls services/logic, replies. No business
rules beyond the allowlist.
"""

from __future__ import annotations

import io
import re
from datetime import date, time

from telegram import InputFile, Update
from telegram.ext import ContextTypes

from agents.assistant import answer_question
from agents.explainer import explain_attendance
from agents.inspire import inspire as inspire_ideas
from agents.recommender import recommend as recommend_agent
from app.config import settings
from app.db import SessionLocal
from app.time import now as local_now
from app.time import today as local_today
from bot import calendar_scan_flow, idea_flow, messages, scan_flow
from bot.triggers import set_silent_mode, silent_mode
from logic.attendance import attendance_snapshot
from logic.folders import build_tree, is_inside, normalize_folder
from logic.gaps import current_class, current_gap, find_gaps, next_class
from logic.recommend import recommend as recommend_commands
from logic.recommend import situation_text
from logic.tags import normalize_tag
from logic.vault import VAULT_ZIP_NAME, build_vault_zip
from models.academic import AttendanceLog, AttendanceStatus, DayOfWeek, Subject
from models.idea import Idea
from services.activity_service import (
    add_activity as create_activity,
    list_activities,
    plan_for_day,
    remove_activity as delete_activity,
)
from services.assistant_service import add_message, build_world_state, recent_messages
from services.attendance_service import counts_for_subject, find_subject, risk_report
from services.calendar_scan_service import CalendarScanError, extract_calendar
from services.calendar_service import add_event, apply_parsed_events, list_events, remove_event
from services.coverage_service import list_coverage, set_coverage
from services.digest_service import build_weekly_digest
from services.exam_service import add_exam, list_exams, remove_exam
from services.export_service import attendance_csv_text
from services.idea_service import (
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
from services.recommend_service import build_situation
from services.scan_service import ScanError, apply_timetable, extract_timetable, match_subjects
from services.timetable_edit_service import clear_timetable, delete_slot, list_slots, upsert_slot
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
    today = local_today()
    now = local_now().time()
    with SessionLocal() as db:
        entries = entries_for_date(db, today)
        plan = plan_for_day(db, today)
        exams = list_exams(db)
        open_ideas = count_open(db, update.effective_chat.id)
    slots = slots_for_entries(entries)
    cls = current_class(slots, now)
    gap = current_gap(slots, now)
    nxt = next_class(slots, now)
    in_class = entry_for_slot(entries, cls) if cls else None
    upcoming = entry_for_slot(entries, nxt) if nxt else None
    await update.effective_message.reply_text(
        messages.day_status_text(
            entries, find_gaps(slots), now, in_class, gap, upcoming, plan, exams, open_ideas
        )
    )


async def recommend(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """The agentic /recommend: the best command for right now.

    Deterministic core (logic.recommend) ranks the candidates from the
    computed situation; the LLM (agents.recommender) phrases the pick, or a
    template without GROQ_API_KEY. Recommends only — never acts.
    """
    if not await _authorized(update):
        return
    with SessionLocal() as db:
        situation = build_situation(db, update.effective_chat.id, silent=silent_mode(db))
    suggestions = recommend_commands(situation)
    text = await recommend_agent(situation_text(situation), suggestions[:4])
    await update.effective_message.reply_text(text)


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
    now = local_now().time()
    with SessionLocal() as db:
        world_state = build_world_state(db, now)
        history = recent_messages(db, chat_id)
        add_message(db, chat_id, "human", question)
    answer = await answer_question(question, world_state, history)
    with SessionLocal() as db:
        add_message(db, chat_id, "assistant", answer)
    await update.effective_message.reply_text(answer)


async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Abort a pending /scan flow or an armed idea edit."""
    if not await _authorized(update):
        return
    scan_flow.cancel(update.effective_chat.id)
    idea_flow.cancel(update.effective_chat.id)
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
    """Process a photo only when a flow is awaiting one (scan, calendar scan,
    or the /idea photo capture). Photos sent otherwise are ignored — saving
    is command-gated, never automatic."""
    if not await _authorized(update):
        return
    chat_id = update.effective_chat.id
    awaiting_scan = scan_flow.awaiting_photo(chat_id)
    awaiting_calendar = calendar_scan_flow.awaiting_photo(chat_id)
    awaiting_idea_photo = idea_flow.awaiting_photo(chat_id)
    if not awaiting_scan and not awaiting_calendar and not awaiting_idea_photo:
        return  # not in any flow — ignore the photo

    if awaiting_calendar and not awaiting_scan:
        calendar_scan_flow.photo_received(chat_id)
        photo = update.message.photo[-1]  # largest size
        file = await context.bot.get_file(photo.file_id)
        image_bytes = bytes(await file.download_as_bytearray())
        try:
            events = extract_calendar(image_bytes)
        except CalendarScanError as exc:
            calendar_scan_flow.retry(chat_id)
            await update.effective_message.reply_text(
                messages.scan_failed_text(str(exc)) + "\n\nSend another photo, or /cancel."
            )
            return
        calendar_scan_flow.store(chat_id, events)
        await update.effective_message.reply_text(
            messages.calendar_scan_preview_text(events),
            reply_markup=messages.calendar_scan_preview_markup(),
        )
        return

    if awaiting_scan:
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
        return

    # An /idea photo capture is armed — save the photo (and caption) as an idea.
    idea_flow.photo_received(chat_id)
    photo = update.message.photo[-1]  # largest size
    caption = (update.message.caption or "").strip()
    with SessionLocal() as db:
        idea = create_idea(db, chat_id, caption, photo_file_id=photo.file_id)
        idea_id = idea.id
    await update.effective_message.reply_text(
        messages.idea_saved_text(idea_id),
        reply_markup=messages.idea_saved_markup(idea_id),
    )


_DURATION_RE = re.compile(r"^(\d+)(h|hr|hrs|min|m)?$", re.IGNORECASE)

_DAY_ALIASES = {
    "mon": DayOfWeek.MONDAY, "monday": DayOfWeek.MONDAY,
    "tue": DayOfWeek.TUESDAY, "tues": DayOfWeek.TUESDAY, "tuesday": DayOfWeek.TUESDAY,
    "wed": DayOfWeek.WEDNESDAY, "wednesday": DayOfWeek.WEDNESDAY,
    "thu": DayOfWeek.THURSDAY, "thur": DayOfWeek.THURSDAY,
    "thurs": DayOfWeek.THURSDAY, "thursday": DayOfWeek.THURSDAY,
    "fri": DayOfWeek.FRIDAY, "friday": DayOfWeek.FRIDAY,
    "sat": DayOfWeek.SATURDAY, "saturday": DayOfWeek.SATURDAY,
    "sun": DayOfWeek.SUNDAY, "sunday": DayOfWeek.SUNDAY,
}

_TIME_RANGE_RE = re.compile(r"^(\d{1,2}):(\d{2})-(\d{1,2}):(\d{2})$")
_CLOCK_RE = re.compile(r"^(\d{1,2}):(\d{2})$")


def _parse_day(raw: str) -> DayOfWeek | None:
    return _DAY_ALIASES.get(raw.strip().lower())


def _parse_time_range(raw: str) -> tuple[time, time] | None:
    """Parse '09:00-09:55' into (start, end); None on garbage or start >= end."""
    m = _TIME_RANGE_RE.match(raw.strip())
    if m is None:
        return None
    h1, m1, h2, m2 = (int(g) for g in m.groups())
    try:
        start, end = time(h1, m1), time(h2, m2)
    except ValueError:
        return None
    if start >= end:
        return None
    return start, end


def _parse_clock(raw: str) -> time | None:
    """Parse '09:00' into a time; None on garbage."""
    m = _CLOCK_RE.match(raw.strip())
    if m is None:
        return None
    h, minute = (int(g) for g in m.groups())
    try:
        return time(h, minute)
    except ValueError:
        return None


def _parse_date_arg(raw: str) -> date | None:
    try:
        return date.fromisoformat(raw.strip())
    except ValueError:
        return None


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
    """Slice H/I: add a daily goal — /add DSA 4h, /add Japanese 30min,
    /add DSA 4h min 1h (viable-effort floor for negotiation)."""
    if not await _authorized(update):
        return
    args = list(context.args or [])
    if not args:
        await update.effective_message.reply_text(messages.activity_usage_text())
        return
    min_minutes = None
    if any(a.lower() == "min" for a in args):
        idx = next(i for i, a in enumerate(args) if a.lower() == "min")
        if idx + 1 >= len(args):
            await update.effective_message.reply_text(messages.activity_usage_text())
            return
        min_minutes = _parse_duration(args[idx + 1])
        if min_minutes is None:
            await update.effective_message.reply_text(messages.activity_usage_text())
            return
        args = args[:idx]
    if len(args) < 2:
        await update.effective_message.reply_text(messages.activity_usage_text())
        return
    *name_parts, duration_raw = args
    minutes = _parse_duration(duration_raw)
    if minutes is None or not name_parts:
        await update.effective_message.reply_text(messages.activity_usage_text())
        return
    name = " ".join(name_parts).strip()
    with SessionLocal() as db:
        try:
            activity = create_activity(db, name, minutes, min_minutes=min_minutes)
        except ValueError as exc:
            await update.effective_message.reply_text(str(exc))
            return
        plan = plan_for_day(db, local_today())
        # Snapshot inside the session — commit expires ORM attributes.
        added_name, added_minutes = activity.name, activity.minutes_per_day
    await update.effective_message.reply_text(
        messages.activity_added_text(added_name, added_minutes, min_minutes)
        + "\n\n"
        + messages.activity_plan_text(plan)
    )


async def activities(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Slice H: list daily goals + today's plan."""
    if not await _authorized(update):
        return
    with SessionLocal() as db:
        goals = list_activities(db)
        plan = plan_for_day(db, local_today())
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


# --- idea inbox (/ideas · /idea · /inspire) ------------------------------


def _idea_snapshot(rows: list[Idea]) -> list[Idea]:
    """Copy scalar fields inside the session (detached-safety convention).

    Idea has no relationships, but the codebase convention is to snapshot
    inside the session rather than read ORM rows after it closes.
    """
    return [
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


async def _send_idea(message, idea) -> None:
    """Send an idea's full view — photo + caption when it has one, else text."""
    if idea.photo_file_id:
        await message.reply_photo(
            photo=idea.photo_file_id, caption=messages.idea_view_caption(idea)
        )
    else:
        await message.reply_text(messages.idea_view_text(idea))


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Plain text is ignored unless an idea edit is armed (the ✏️ button).

    Saving is command-gated: ideas are only created by /idea <text> or the
    /idea photo flow — never by an unhandled message. Commands don't reach
    this handler (PTB routes them first; it's registered with ~filters.COMMAND).
    """
    if not await _authorized(update):
        return
    chat_id = update.effective_chat.id
    text = (update.message.text or "").strip()
    if not text:
        return
    editing = idea_flow.editing_idea(chat_id)
    if editing is None:
        return  # not an armed edit — ignore
    idea_flow.finish_edit(chat_id)
    with SessionLocal() as db:
        try:
            updated = update_idea(db, chat_id, editing, content=text)
        except ValueError as exc:
            await update.effective_message.reply_text(str(exc))
            return
        if updated is None:
            await update.effective_message.reply_text(messages.idea_not_found_text(editing))
            return
    await update.effective_message.reply_text(messages.idea_edited_text(editing))


async def idea(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """The brain inbox — /idea, /idea <id>, /idea <text...>,
    /idea view|edit|done|del <id> [text...]."""
    if not await _authorized(update):
        return
    args = list(context.args or [])
    if not args:
        await update.effective_message.reply_text(messages.idea_usage_text())
        return
    chat_id = update.effective_chat.id
    first = args[0].lower()

    if first == "photo" and len(args) == 1:
        # Command-gated photo capture: the next photo becomes an idea.
        # Only when 'photo' is the whole command — '/idea photo idea' is a
        # text idea, not a flow.
        idea_flow.begin_photo(chat_id)
        await update.effective_message.reply_text(messages.idea_photo_instructions_text())
        return

    if first.isdigit():  # /idea 5 → view
        with SessionLocal() as db:
            idea_row = get_idea(db, chat_id, int(first))
            snapshot = _idea_snapshot([idea_row])[0] if idea_row else None
        if snapshot is None:
            await update.effective_message.reply_text(messages.idea_not_found_text(int(first)))
            return
        await _send_idea(update.effective_message, snapshot)
        return

    if first in ("folder", "move"):
        # /idea folder <id> [<path...>] — file an idea (no path = Inbox).
        # The rest of the args join into the folder path, so spaces are fine:
        # '/idea folder 5 study notes' → folder 'study notes'.
        if len(args) < 2 or not args[1].isdigit():
            await update.effective_message.reply_text(messages.idea_usage_text())
            return
        idea_id = int(args[1])
        path = " ".join(args[2:]).strip() if args[2:] else ""
        with SessionLocal() as db:
            moved = set_folder(db, chat_id, idea_id, path or None)
            if moved is not None:
                folder = moved.folder  # snapshot inside the session
        if moved is None:
            await update.effective_message.reply_text(messages.idea_not_found_text(idea_id))
            return
        await update.effective_message.reply_text(messages.idea_moved_text(idea_id, folder))
        return

    if first in ("view", "edit", "done", "del", "delete", "tag"):
        if len(args) < 2 or not args[1].isdigit():
            await update.effective_message.reply_text(messages.idea_usage_text())
            return
        idea_id = int(args[1])
        if first == "view":
            with SessionLocal() as db:
                idea_row = get_idea(db, chat_id, idea_id)
                snapshot = _idea_snapshot([idea_row])[0] if idea_row else None
            if snapshot is None:
                await update.effective_message.reply_text(messages.idea_not_found_text(idea_id))
                return
            await _send_idea(update.effective_message, snapshot)
            return
        if first in ("del", "delete"):
            with SessionLocal() as db:
                removed = delete_idea(db, chat_id, idea_id)
            await update.effective_message.reply_text(
                messages.idea_deleted_text(idea_id)
                if removed
                else messages.idea_not_found_text(idea_id)
            )
            return
        if first == "done":
            with SessionLocal() as db:
                toggled = toggle_idea(db, chat_id, idea_id)
                status = toggled.status if toggled is not None else None
            if status is None:
                await update.effective_message.reply_text(messages.idea_not_found_text(idea_id))
                return
            await update.effective_message.reply_text(messages.idea_status_text(idea_id, status))
            return
        if first == "tag":
            # Tags replace the auto-extracted ones (photo ideas have no text).
            with SessionLocal() as db:
                tagged = set_tags(db, chat_id, idea_id, args[2:])
                tags = list(tagged.tags) if tagged is not None else None
            if tags is None:
                await update.effective_message.reply_text(messages.idea_not_found_text(idea_id))
                return
            await update.effective_message.reply_text(messages.idea_tags_text(idea_id, tags))
            return
        # edit
        new_text = " ".join(args[2:]).strip()
        if not new_text:
            with SessionLocal() as db:
                existing = get_idea(db, chat_id, idea_id)
            if existing is None:
                await update.effective_message.reply_text(messages.idea_not_found_text(idea_id))
                return
            idea_flow.begin_edit(chat_id, idea_id)
            await update.effective_message.reply_text(messages.idea_edit_prompt_text(idea_id))
            return
        with SessionLocal() as db:
            try:
                updated = update_idea(db, chat_id, idea_id, content=new_text)
            except ValueError as exc:
                await update.effective_message.reply_text(str(exc))
                return
            if updated is None:
                await update.effective_message.reply_text(messages.idea_not_found_text(idea_id))
                return
        await update.effective_message.reply_text(messages.idea_edited_text(idea_id))
        return

    # free text → capture directly
    text = " ".join(args).strip()
    with SessionLocal() as db:
        try:
            created = create_idea(db, chat_id, text)
        except ValueError as exc:
            await update.effective_message.reply_text(str(exc))
            return
        idea_id = created.id
    await update.effective_message.reply_text(
        messages.idea_saved_text(idea_id),
        reply_markup=messages.idea_saved_markup(idea_id),
    )


async def ideas(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """The brain's explorer — Obsidian-style, tree first.

    /ideas            → folder tree (Inbox + nested folders with open counts);
                       falls back to the flat inbox list when nothing is
                       filed yet, so a new user still sees their ideas.
    /ideas <folder>   → one folder's ideas (extra args join the path, so
                       '/ideas study notes' opens 'study notes').
    /ideas <#tag>     → ideas carrying that tag (must be the whole command).
    """
    if not await _authorized(update):
        return
    args = list(context.args or [])
    chat_id = update.effective_chat.id
    if args and args[0].startswith("#"):
        # Tag filter — a tag is the whole command; extra words are ambiguous.
        if len(args) > 1:
            await update.effective_message.reply_text(messages.idea_usage_text())
            return
        tag = normalize_tag(args[0])
        if tag is None:
            await update.effective_message.reply_text(messages.idea_usage_text())
            return
        with SessionLocal() as db:
            rows = _idea_snapshot(list_ideas(db, chat_id, tag=tag))
        await update.effective_message.reply_text(messages.ideas_list_text(rows, tag=tag))
        return
    if args:
        raw = " ".join(args).strip()
        # 'inbox' is the root of the vault (folder == "") — the one path the
        # tree can't open. Special-cased so Inbox ideas never become
        # unreachable once folders exist.
        if raw.lower() == "inbox":
            with SessionLocal() as db:
                rows = _idea_snapshot(list_ideas(db, chat_id, folder=""))
            await update.effective_message.reply_text(
                messages.ideas_list_text(rows, folder="Inbox")
            )
            return
        # Folder filter — the remaining args are the folder path (spaces ok).
        folder = normalize_folder(raw)
        if folder is None:
            await update.effective_message.reply_text(messages.idea_usage_text())
            return
        subfolders: list[str] = []
        with SessionLocal() as db:
            rows = _idea_snapshot(list_ideas(db, chat_id, folder=folder))
            if not rows:
                # Suggest the nested folders below, so a parent tap isn't a dead end.
                subfolders = [
                    path
                    for path in folder_summary(db, chat_id)
                    if path != folder and is_inside(path, folder)
                ]
        await update.effective_message.reply_text(
            messages.ideas_list_text(rows, folder=folder, subfolders=subfolders)
        )
        return
    # No arguments: the tree. When nothing is filed yet, the tree is just
    # an empty Inbox — show the flat list instead (lower friction).
    with SessionLocal() as db:
        summary = folder_summary(db, chat_id)
        if summary:
            inbox_open = count_inbox_open(db, chat_id)
            text = messages.folder_tree_text(build_tree(summary), inbox_open)
        else:
            rows = _idea_snapshot(list_ideas(db, chat_id))
            text = messages.ideas_list_text(rows)
    await update.effective_message.reply_text(text)


async def docs(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Compile the brain into a markdown plan document (/docs)."""
    if not await _authorized(update):
        return
    with SessionLocal() as db:
        rows = _idea_snapshot(list_ideas(db, update.effective_chat.id))
    if not rows:
        await update.effective_message.reply_text(messages.docs_empty_text())
        return
    markdown = messages.ideas_docs_markdown(rows, generated_at=local_now().strftime("%Y-%m-%d %H:%M"))
    await update.effective_message.reply_document(
        document=InputFile(io.BytesIO(markdown.encode("utf-8")), filename="brain_plan.md"),
        caption="📄 Your ideas as a markdown plan",
    )


async def vault(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Export the brain as an Obsidian vault — a ZIP of .md notes, one per
    idea at its folder path, with frontmatter and [[wiki-links]] (/vault).
    """
    if not await _authorized(update):
        return
    with SessionLocal() as db:
        rows = _idea_snapshot(list_ideas(db, update.effective_chat.id))
    if not rows:
        await update.effective_message.reply_text(messages.vault_empty_text())
        return
    data = build_vault_zip(rows, generated_at=local_now().strftime("%Y-%m-%d %H:%M"))
    await update.effective_message.reply_document(
        document=InputFile(io.BytesIO(data), filename=VAULT_ZIP_NAME),
        caption="🗂 Your ideas as an Obsidian vault — unzip, then open the folder as a vault",
    )


async def inspire(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Brainstorm: chunk open ideas (optionally only a #tag's) and/or a topic."""
    if not await _authorized(update):
        return
    args = list(context.args or [])
    tag = topic = None
    if args and args[0].startswith("#"):
        # A tag is the whole command — extra words after it are ambiguous.
        if len(args) > 1:
            await update.effective_message.reply_text(messages.inspire_usage_text())
            return
        tag = normalize_tag(args[0])
        if tag is None:
            await update.effective_message.reply_text(messages.inspire_usage_text())
            return
    else:
        topic = " ".join(args).strip() or None
    with SessionLocal() as db:
        rows = _idea_snapshot(list_ideas(db, update.effective_chat.id, tag=tag))
    if tag and not rows:
        await update.effective_message.reply_text(
            f"🧠 No ideas tagged #{tag}. Use /ideas to see your tags."
        )
        return
    if not topic and not any(i.status == "open" for i in rows):
        await update.effective_message.reply_text(messages.inspire_usage_text())
        return
    text = await inspire_ideas(rows, topic, tag)
    await update.effective_message.reply_text(text)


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
    elif data.startswith("calscan:"):
        await _handle_calscan_callback(query, data)
    elif data.startswith("idea:"):
        await _handle_idea_callback(query, data)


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
    # Format: gap:<YYYY-MM-DD>:<HH:MM>:<DO|SKIP> — five colon-separated
    # segments because the start time contains a colon. A naive split that
    # assumed four segments silently dropped every tap.
    parts = data.split(":")
    if len(parts) != 5:
        return
    _prefix, _day_str, _hour, _minute, action = parts
    if action == "DO":
        await query.edit_message_text("Nice — go get it! 💪")
    else:
        await query.edit_message_text("Skipped. I'll catch you at the next gap.")


async def _handle_idea_callback(query, data: str) -> None:
    """One-tap actions on a captured idea (view / edit / done / delete)."""
    parts = data.split(":")
    if len(parts) != 3 or not parts[2].isdigit():
        return  # stale or malformed — ignore silently
    _prefix, action, idea_id_raw = parts
    idea_id = int(idea_id_raw)
    chat_id = query.message.chat.id

    if action == "view":
        with SessionLocal() as db:
            idea_row = get_idea(db, chat_id, idea_id)
            snapshot = _idea_snapshot([idea_row])[0] if idea_row else None
        if snapshot is None:
            await query.edit_message_text(messages.idea_not_found_text(idea_id))
            return
        await _send_idea(query.message, snapshot)
        return
    if action == "edit":
        with SessionLocal() as db:
            idea_row = get_idea(db, chat_id, idea_id)
        if idea_row is None:
            await query.edit_message_text(messages.idea_not_found_text(idea_id))
            return
        idea_flow.begin_edit(chat_id, idea_id)
        await query.edit_message_text(messages.idea_edit_prompt_text(idea_id))
        return
    if action == "done":
        with SessionLocal() as db:
            toggled = toggle_idea(db, chat_id, idea_id)
            status = toggled.status if toggled is not None else None
        if status is None:
            await query.edit_message_text(messages.idea_not_found_text(idea_id))
            return
        await query.edit_message_text(messages.idea_status_text(idea_id, status))
        return
    if action == "del":
        await query.edit_message_text(
            messages.idea_delete_confirm_text(idea_id),
            reply_markup=messages.idea_delete_confirm_markup(idea_id),
        )
        return
    if action == "delyes":
        with SessionLocal() as db:
            removed = delete_idea(db, chat_id, idea_id)
        await query.edit_message_text(
            messages.idea_deleted_text(idea_id)
            if removed
            else messages.idea_not_found_text(idea_id)
        )
        return
    if action == "delnope":
        await query.edit_message_text(messages.idea_kept_text(idea_id))


async def _handle_calscan_callback(query, data: str) -> None:
    """Confirm /calendar scan: add the extracted events, retry, or cancel."""
    chat_id = query.message.chat.id
    action = data.split(":", 1)[1] if ":" in data else ""
    if action == "apply":
        pending = calendar_scan_flow.take(chat_id)
        if pending is None:
            await query.edit_message_text("This scan has expired — run /calendar scan again.")
            return
        with SessionLocal() as db:
            result = apply_parsed_events(db, pending.events)
        await query.edit_message_text(
            messages.calendar_scan_applied_text(result.added, result.skipped)
        )
    elif action == "retry":
        calendar_scan_flow.retry(chat_id)
        await query.edit_message_text(messages.calendar_scan_instructions_text())
    else:  # cancel
        calendar_scan_flow.cancel(chat_id)
        await query.edit_message_text(messages.scan_cancelled_text())


# --- manual timetable editing (/edit) ---------------------------------------


async def edit(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Fix a single timetable slot without re-scanning a photo.

    /edit                     → list the timetable + usage
    /edit <day> <HH:MM-HH:MM> <subject> [room]   → set/replace a slot
    /edit del <day> <HH:MM>   → delete a slot
    /edit clear               → wipe the timetable
    """
    if not await _authorized(update):
        return
    args = list(context.args or [])
    if not args:
        with SessionLocal() as db:
            slots = list_slots(db)
            # Render inside the session — slot.subject is a lazy relationship
            # that raises DetachedInstanceError once the session closes.
            text = messages.timetable_text(slots) + "\n\n" + messages.edit_usage_text()
        await update.effective_message.reply_text(text)
        return
    if args[0].lower() == "clear":
        with SessionLocal() as db:
            count = clear_timetable(db)
        await update.effective_message.reply_text(messages.edit_cleared_text(count))
        return
    if args[0].lower() == "del":
        if len(args) < 3:
            await update.effective_message.reply_text(messages.edit_usage_text())
            return
        day = _parse_day(args[1])
        start = _parse_clock(args[2])
        if day is None or start is None:
            await update.effective_message.reply_text(messages.edit_usage_text())
            return
        with SessionLocal() as db:
            removed = delete_slot(db, day, start)
        await update.effective_message.reply_text(
            messages.edit_deleted_text(day, start)
            if removed
            else messages.edit_not_found_text(day, start)
        )
        return
    if len(args) < 3:
        await update.effective_message.reply_text(messages.edit_usage_text())
        return
    day = _parse_day(args[0])
    time_range = _parse_time_range(args[1])
    if day is None or time_range is None:
        await update.effective_message.reply_text(messages.edit_usage_text())
        return
    start, end = time_range
    subject_arg = args[2]
    room = " ".join(args[3:]).strip() or None
    is_lab = "lab" in subject_arg.lower()
    with SessionLocal() as db:
        try:
            slot = upsert_slot(db, day, start, end, subject_arg, room=room, is_lab=is_lab)
        except ValueError as exc:
            await update.effective_message.reply_text(str(exc))
            return
        subject_name = slot.subject.name
    await update.effective_message.reply_text(
        messages.edit_ok_text(day, start, end, subject_name, room)
    )


# --- exams (/exam) ----------------------------------------------------------


async def exam(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Exam countdowns — /exam, /exam add, /exam del."""
    if not await _authorized(update):
        return
    args = list(context.args or [])
    if not args or args[0].lower() in ("list",):
        with SessionLocal() as db:
            exams = list_exams(db)
        await update.effective_message.reply_text(messages.exam_list_text(exams))
        return
    action = args[0].lower()
    if action == "add":
        date_idx = next(
            (i for i, a in enumerate(args[1:], 1) if _parse_date_arg(a) is not None),
            None,
        )
        if date_idx is None or date_idx <= 1:
            await update.effective_message.reply_text(messages.exam_usage_text())
            return
        subject_arg = " ".join(args[1:date_idx]).strip()
        exam_date = _parse_date_arg(args[date_idx])
        label = " ".join(args[date_idx + 1 :]).strip() or None
        if not subject_arg or exam_date is None:
            await update.effective_message.reply_text(messages.exam_usage_text())
            return
        with SessionLocal() as db:
            try:
                created = add_exam(db, subject_arg, exam_date, label)
            except ValueError as exc:
                await update.effective_message.reply_text(str(exc))
                return
            subject_name = created.subject.name
        await update.effective_message.reply_text(
            messages.exam_added_text(subject_name, exam_date, label)
        )
        return
    if action == "del":
        subject_arg = " ".join(args[1:]).strip()
        if not subject_arg:
            await update.effective_message.reply_text(messages.exam_usage_text())
            return
        with SessionLocal() as db:
            removed = remove_exam(db, subject_arg)
        await update.effective_message.reply_text(
            messages.exam_removed_text(subject_arg)
            if removed
            else f"No exam found for '{subject_arg}'."
        )
        return
    await update.effective_message.reply_text(messages.exam_usage_text())


# --- academic calendar (/calendar) -------------------------------------------


async def calendar(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Academic calendar — /calendar, add, del, scan (photo ingestion)."""
    if not await _authorized(update):
        return
    args = list(context.args or [])
    if not args or args[0].lower() == "list":
        with SessionLocal() as db:
            events = list_events(db)
        await update.effective_message.reply_text(messages.calendar_list_text(events))
        return
    action = args[0].lower()
    if action == "scan":
        calendar_scan_flow.begin(update.effective_chat.id)
        await update.effective_message.reply_text(messages.calendar_scan_instructions_text())
        return
    if action == "add":
        if len(args) < 3:
            await update.effective_message.reply_text(messages.calendar_usage_text())
            return
        event_date = _parse_date_arg(args[1])
        title = " ".join(args[2:]).strip()
        if event_date is None or not title:
            await update.effective_message.reply_text(messages.calendar_usage_text())
            return
        with SessionLocal() as db:
            try:
                event = add_event(db, event_date, title, kind="AUTO")
            except ValueError as exc:
                await update.effective_message.reply_text(str(exc))
                return
            # Snapshot inside the session — commit expires ORM attributes.
            added = (event.title, event.event_date, event.kind)
        await update.effective_message.reply_text(messages.calendar_added_text(*added))
        return
    if action == "del":
        if len(args) < 2:
            await update.effective_message.reply_text(messages.calendar_usage_text())
            return
        event_date = _parse_date_arg(args[1])
        title = " ".join(args[2:]).strip() or None
        if event_date is None:
            await update.effective_message.reply_text(messages.calendar_usage_text())
            return
        with SessionLocal() as db:
            removed = remove_event(db, event_date, title)
        await update.effective_message.reply_text(
            messages.calendar_removed_text(event_date, title)
            if removed
            else messages.calendar_not_found_text(event_date, title)
        )
        return
    await update.effective_message.reply_text(messages.calendar_usage_text())


# --- CSV export (/export) ----------------------------------------------------


async def export(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Send the full attendance history as a CSV document."""
    if not await _authorized(update):
        return
    with SessionLocal() as db:
        csv_text = attendance_csv_text(db)
    if csv_text.count("\n") <= 1:  # header only
        await update.effective_message.reply_text(messages.export_empty_text())
        return
    await update.effective_message.reply_document(
        document=InputFile(
            io.BytesIO(csv_text.encode("utf-8")), filename="lumina_attendance.csv"
        ),
        caption="📊 Attendance export",
    )


# --- syllabus coverage (/syllabus) -------------------------------------------


async def syllabus(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Syllabus coverage — /syllabus, /syllabus <subject> <covered>/<total>."""
    if not await _authorized(update):
        return
    args = list(context.args or [])
    if not args:
        with SessionLocal() as db:
            rows = list_coverage(db)
            # Render inside the session — same detached-relationship rule.
            text = messages.syllabus_list_text(rows)
        await update.effective_message.reply_text(text)
        return
    slash_idx = next(
        (
            i
            for i, a in enumerate(args)
            if "/" in a
            and a.split("/", 1)[0].isdigit()
            and a.split("/", 1)[1].isdigit()
        ),
        None,
    )
    if slash_idx is not None:
        covered, total = (int(x) for x in args[slash_idx].split("/", 1))
        subject_arg = " ".join(args[:slash_idx]).strip()
    elif len(args) >= 3 and args[-2].isdigit() and args[-1].isdigit():
        covered, total = int(args[-2]), int(args[-1])
        subject_arg = " ".join(args[:-2]).strip()
    else:
        await update.effective_message.reply_text(messages.syllabus_usage_text())
        return
    if not subject_arg:
        await update.effective_message.reply_text(messages.syllabus_usage_text())
        return
    with SessionLocal() as db:
        try:
            subject, snapshot = set_coverage(db, subject_arg, covered, total)
        except ValueError as exc:
            await update.effective_message.reply_text(str(exc))
            return
        # Snapshot inside the session — commit expires ORM attributes.
        subject_name = subject.name
    await update.effective_message.reply_text(
        messages.syllabus_set_text(subject_name, snapshot)
    )


# --- weekly digest (/digest) --------------------------------------------------


async def digest(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Send the deterministic week-in-review on demand."""
    if not await _authorized(update):
        return
    with SessionLocal() as db:
        digest = build_weekly_digest(db)
    await update.effective_message.reply_text(messages.weekly_digest_text(digest))
