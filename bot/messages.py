"""Pure message formatting + inline keyboard builders for the bot.

No network, no DB — everything here is deterministic and testable.
"""

from __future__ import annotations

import html
from datetime import date, time

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from bot.formatting import bar
from logic.attendance import RiskTier
from logic.calendar_scan import ParsedCalendarEvent
from logic.coverage import CoverageSnapshot
from logic.gaps import Gap
from logic.scan import ParsedTimetable
from logic.scheduling import ActivityPlan, format_minutes
from models.academic import DayOfWeek, TimetableSlot
from models.calendar import CalendarEvent
from models.idea import Idea
from services.idea_service import DONE, OPEN
from services.attendance_service import SubjectRisk
from services.digest_service import WeeklyDigest
from services.exam_service import ExamCountdown
from services.scan_service import ScanPreview, ScanResult
from services.timetable_service import TimetableEntry

TIER_ICON = {
    RiskTier.SAFE: "🟢",
    RiskTier.WARNING: "🟡",
    RiskTier.CRITICAL: "🔴",
}

WELCOME_TEXT = (
    "👋 Welcome to Lumina — your agentic academic OS.\n\n"
    "Eleven words is all you need:\n"
    "/today — your day: classes, gaps, plan, risk\n"
    "/goal — daily goals (list · add · remove)\n"
    "/timetable — the week (view · scan a photo · edit)\n"
    "/academic — exams · calendar · syllabus\n"
    "/idea — your brain: save, view, tree, docs, vault\n"
    "/inspire — ideas into 5-minute next steps\n"
    "/ask — Q&A from your facts (/ask why <subject>)\n"
    "/recommend — I'll pick the best command for right now\n"
    "/silent on|off — pause/resume nudges · /cancel — stop a flow\n\n"
    "Old names like /status, /report, /scan, /docs still work — they're "
    "just not advertised. Type / and tap a command, or ask /recommend.\n\n"
    "I'll nudge you after classes to log attendance (one tap), suggest "
    "what to do in free gaps, and warn you before attendance risk becomes a problem."
)


# --- umbrella command usage (the 11-command surface) -------------------------


def today_usage_text() -> str:
    return (
        "Usage:\n"
        "/today — your day: classes, gaps, plan, exams, now\n"
        "/today report — attendance risk report\n"
        "/today week — weekly digest\n"
        "/today export — attendance history as CSV\n\n"
        "Old names that still work: /status, /report, /digest, /export."
    )


def goal_usage_text() -> str:
    return (
        "Usage:\n"
        "/goal — your daily goals and today's plan\n"
        "/goal add <name> <duration> [min <duration>] — set a goal\n"
        "  e.g. /goal add DSA 4h · /goal add Japanese 30min\n"
        "/goal remove <name> — delete a goal\n\n"
        "Old names that still work: /activities, /add, /remove."
    )


def timetable_usage_text() -> str:
    return (
        "Usage:\n"
        "/timetable — the whole week\n"
        "/timetable scan — import a timetable from a photo\n"
        "/timetable edit <day> <HH:MM-HH:MM> <subject> [room] — set a slot\n"
        "/timetable del <day> <HH:MM> — delete a slot · /timetable clear — wipe it\n\n"
        "Old names that still work: /scan, /edit."
    )


def academic_usage_text() -> str:
    return (
        "Usage:\n"
        "/academic — exams, calendar, and syllabus in one view\n"
        "/academic exam [add|del ...] — exam countdowns\n"
        "/academic calendar [add|del|scan ...] — academic calendar\n"
        "/academic syllabus [<subject> <covered>/<total>] — coverage\n\n"
        "Old names that still work: /exam, /calendar, /syllabus."
    )


def ask_usage_text() -> str:
    return (
        "Usage:\n"
        "/ask <question> — Q&A from your computed facts\n"
        "  e.g. /ask which subject can I safely skip this week?\n"
        "/ask why <subject> — why you should (not) skip a subject\n"
        "  e.g. /ask why DBMS\n"
        "I'm read-only — I answer from computed facts, I never change anything."
    )


def academic_overview_text(exams, events, rows) -> str:
    """The /academic view: exams + calendar + syllabus in one message.

    Takes the same pre-rendered inputs as the three list functions; rows
    must already be loaded inside the session (subject relationships).
    The syllabus section is a <pre> table (HTML parse mode), so the plain
    sections are escaped here to keep the whole message HTML-safe.
    """
    return "\n\n".join(
        [
            "📚 Academic — everything in one place:",
            _html_safe(exam_list_text(exams)),
            _html_safe(calendar_list_text(events)),
            syllabus_list_text(rows),  # already HTML-safe (<pre> table or escaped empty state)
        ]
    )


def attendance_prompt_text(subject: str, start: time, end: time) -> str:
    return (
        f"Did you attend {subject} ({start.strftime('%H:%M')}-{end.strftime('%H:%M')})?\n"
        "Tap one — takes a second."
    )


def attendance_prompt_markup(subject_code: str, day: date) -> InlineKeyboardMarkup:
    key = f"log:{subject_code}:{day.isoformat()}"
    buttons = [
        InlineKeyboardButton("✅ Present", callback_data=f"{key}:PRESENT"),
        InlineKeyboardButton("❌ Absent", callback_data=f"{key}:ABSENT"),
        InlineKeyboardButton("↪ Cancelled", callback_data=f"{key}:CANCELLED"),
    ]
    return InlineKeyboardMarkup([buttons])


# --- per-gap plans (Slice M — the 'one rule') ------------------------------
# The bot asks the user for THEIR plan for each gap, then quotes it back in
# a mid-gap reminder. The plan is always the user's own words, never a guess.


def gap_plan_ask_text(
    duration_minutes: int,
    end: time | None,
    following_subject: str | None,
    hint: str | None = None,
) -> str:
    until = (
        f" until {following_subject} at {end.strftime('%H:%M')}"
        if following_subject and end
        else ""
    )
    hint_line = (
        f"\n(Scheduled: {hint} — but what will you actually do?)" if hint else ""
    )
    return (
        f"🕐 Free for {duration_minutes} minutes{until}.\n"
        "What's the ONE thing you'll do in this gap? Reply with your plan — "
        f"or tap Skip.{hint_line}"
    )


def gap_plan_ask_markup(day: date, start: time) -> InlineKeyboardMarkup:
    key = f"gapask:{day.isoformat()}:{start.strftime('%H:%M')}"
    return InlineKeyboardMarkup([[InlineKeyboardButton("Skip", callback_data=f"{key}:SKIP")]])


def gap_plan_remind_text(
    plan_text: str,
    remaining_minutes: int,
    following_subject: str | None,
    end: time | None,
) -> str:
    until = (
        f" until {following_subject} at {end.strftime('%H:%M')}"
        if following_subject and end
        else ""
    )
    return f"⏰ You said: {plan_text}\n~{remaining_minutes} min left{until}. Go?"


def gap_plan_remind_markup(day: date, start: time) -> InlineKeyboardMarkup:
    key = f"gap:{day.isoformat()}:{start.strftime('%H:%M')}"
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("▶ Start now", callback_data=f"{key}:DO")],
            [InlineKeyboardButton("Skip", callback_data=f"{key}:SKIP")],
        ]
    )


def gap_plan_confirmed_text(plan_text: str) -> str:
    return (
        f"🎯 Got it — \"{plan_text}\".\n"
        "I'll remind you when there's ~15 minutes left."
    )


def gap_plan_stale_text() -> str:
    return "That gap already ended — I'll ask you again at the next one."


def gap_plan_skipped_text() -> str:
    return "No problem — skipping this gap."


def scan_instructions_text() -> str:
    return (
        "📷 Send me a photo of your weekly timetable — I'll read it with a "
        "vision model and let you confirm before anything changes.\n\n"
        "Best results: a straight-on, well-lit photo. Send the photo now."
    )


def scan_preview_text(parsed: ParsedTimetable, preview: ScanPreview) -> str:
    """Preview what a scan would write — including the full day/time schedule
    (the vision model reads times too, and you should eyeball them before
    tapping Apply). ParsedTimetable slots are already day-then-start sorted.
    """
    lines = [
        "📋 I read this from your photo:",
        f"Weekly classes: {preview.slot_count}",
        "",
        "📅 Schedule:",
    ]
    current_day: str | None = None
    for slot in parsed.slots:
        if slot.day != current_day:
            current_day = slot.day
            lines.append(current_day.title())
        lab = " 🧪" if slot.is_lab else ""
        code = f" ({slot.code})" if slot.code else ""
        lines.append(
            f"  {slot.start.strftime('%H:%M')}-{slot.end.strftime('%H:%M')} "
            f"{slot.subject}{lab}{code}"
        )
    lines.append("")
    lines.append(f"Subjects ({len(parsed.subjects)}):")
    lines.extend(
        f"  {s.name}" + (f" ({s.code})" if s.code else "") for s in parsed.subjects
    )
    # The vision model sometimes resolves two different codes to the same
    # name (e.g. CS-3101 and CS-3105 both read as 'Computer Graphics Lab').
    # Flag it so the user double-checks before applying.
    by_name: dict[str, set[str]] = {}
    for s in parsed.subjects:
        by_name.setdefault(s.name, set()).add(s.code or "")
    dupes = sorted(name for name, codes in by_name.items() if len(codes) > 1)
    if dupes:
        lines.append(
            "⚠️ One name was read for multiple codes: "
            + ", ".join(dupes)
            + " — check before applying."
        )
    if preview.new_subjects:
        lines.append("🆕 New subjects to create: " + ", ".join(preview.new_subjects))
    if preview.existing_slots:
        lines.append(f"⚠️ This replaces the current timetable ({preview.existing_slots} slots).")
    lines.append("Apply?")
    return "\n".join(lines)


def scan_preview_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("✅ Apply", callback_data="scan:apply")],
            [
                InlineKeyboardButton("↩ Retry (new photo)", callback_data="scan:retry"),
                InlineKeyboardButton("❌ Cancel", callback_data="scan:cancel"),
            ],
        ]
    )


def scan_applied_text(result: ScanResult, parsed: ParsedTimetable) -> str:
    new = (
        f"\nNew subjects created: {result.subjects_created}" if result.subjects_created else ""
    )
    return (
        f"✅ Timetable updated — {result.slots_written} weekly classes across "
        f"{len(parsed.subjects)} subjects.{new}\n"
        "Attendance history is untouched."
    )


def scan_failed_text(reason: str) -> str:
    return f"❌ {reason}"


def scan_cancelled_text() -> str:
    return "Cancelled — timetable unchanged."


# --- daily activities (Slice H) -------------------------------------------


def activity_usage_text() -> str:
    return (
        "Usage: /goal add <name> <duration> [min <duration>]\n"
        "  /goal add DSA 4h\n  /goal add Japanese 30min\n  /goal add Revision 90\n"
        "  /goal add DSA 4h min 1h   ← minimum viable effort (negotiation)\n\n"
        "/goal — today's plan · /goal remove <name> — delete a goal"
    )


def activity_added_text(name: str, minutes: int, min_minutes: int | None = None) -> str:
    floor = f" (viable floor {format_minutes(min_minutes)})" if min_minutes else ""
    return (
        f"✅ Added: {name} — {format_minutes(minutes)} every day{floor}.\n"
        "I'll schedule it into your free gaps (and suggest it when one starts)."
    )


def activity_removed_text(name: str) -> str:
    return f"Removed {name} from your daily goals."


def activity_list_text(activities) -> str:
    if not activities:
        return "No daily goals yet. Add one with /goal add <name> <duration> — e.g. /goal add DSA 4h."
    lines = ["🎯 Daily goals:"]
    for a in activities:
        lines.append(f"  {a.name} — {format_minutes(a.minutes_per_day)}/day")
    return "\n".join(lines)


def activity_plan_text(plan: ActivityPlan) -> str:
    lines = ["🎯 Today's plan:"]
    if not plan.sessions and not plan.unscheduled and not plan.scaled:
        lines.append("  Nothing scheduled — no free time, or no goals set.")
    for s in plan.sessions:
        lines.append(
            f"  {s.start.strftime('%H:%M')}-{s.end.strftime('%H:%M')} "
            f"{s.activity} ({format_minutes(s.minutes)})"
        )
    for name, wanted, got in plan.scaled:
        lines.append(
            f"  📉 {name}: goal {format_minutes(wanted)}, fit {format_minutes(got)} — scaled down."
        )
    for name, missing in plan.unscheduled:
        lines.append(f"  ⚠️ {name}: {format_minutes(missing)} didn't fit today.")
    return "\n".join(lines)


def risk_alert_text(subjects: list[SubjectRisk]) -> str:
    lines = ["⚠️ Attendance alert:"]
    for entry in subjects:
        snap = entry.snapshot
        lines.append(
            f"{TIER_ICON[snap.tier]} {entry.name}: {snap.percentage:.1f}% "
            f"{bar(snap.percentage)} ({snap.present}/{snap.total})"
        )
        if snap.tier is RiskTier.CRITICAL:
            if snap.recovery_if_skip_next:
                lines.append(
                    f"   Skip one more → you'll need {snap.recovery_if_skip_next} "
                    "straight classes to recover."
                )
            else:
                lines.append(f"   You must attend the next {snap.recovery_classes} classes.")
        elif snap.tier is RiskTier.WARNING:
            lines.append(f"   You can skip at most {snap.bunk_allowance} more class(es).")
    return "\n".join(lines)


def report_text(subjects: list[SubjectRisk]) -> str:
    if not subjects:
        return "No attendance data yet. Log a few classes first!"
    lines = ["📊 Attendance report:"]
    for entry in subjects:
        snap = entry.snapshot
        lines.append(
            f"{TIER_ICON[snap.tier]} {entry.name}: {snap.percentage:.1f}% "
            f"{bar(snap.percentage)} ({snap.present}/{snap.total}) · "
            f"bunk {snap.bunk_allowance} · recover {snap.recovery_classes} · "
            f"skip 1 → {snap.recovery_if_skip_next}"
        )
    return "\n".join(lines)


def _exam_line(exam: ExamCountdown) -> str:
    if exam.days_until < 0:
        timing = f"passed ({-exam.days_until}d ago)"
    elif exam.days_until == 0:
        timing = "today"
    else:
        timing = f"in {exam.days_until}d"
    label = f" ({exam.label})" if exam.label else ""
    return (
        f"  📝 {exam.subject_name}{label}: {timing} — "
        f"{exam.classes_remaining} classes left"
    )


def day_status_text(
    entries: list[TimetableEntry],
    gaps: list[Gap],
    now: time,
    in_class: TimetableEntry | None,
    current_gap: Gap | None,
    upcoming: TimetableEntry | None,
    plan: ActivityPlan | None = None,
    exams: list[ExamCountdown] | None = None,
    open_ideas: int | None = None,
) -> str:
    lines = [f"🗓 {now.strftime('%A')} · now {now.strftime('%H:%M')}"]
    if not entries:
        lines.append("No classes today.")
    else:
        lines.append("Classes:")
        for e in entries:
            room = f" @ {e.room}" if e.room else ""
            lines.append(f"  {e.start.strftime('%H:%M')}-{e.end.strftime('%H:%M')} {e.subject}{room}")
    if gaps:
        lines.append("Free gaps:")
        for g in gaps:
            following = next((e for e in entries if e.start == g.end), None)
            label = f" before {following.subject}" if following else ""
            lines.append(
                f"  {g.start.strftime('%H:%M')}-{g.end.strftime('%H:%M')} ({g.duration_minutes} min){label}"
            )
    lines.append("Now:")
    if in_class:
        lines.append(f"  In class ({in_class.subject}) until {in_class.end.strftime('%H:%M')}")
    elif current_gap:
        lines.append(
            f"  Free for {current_gap.duration_minutes} min until {current_gap.end.strftime('%H:%M')}"
        )
    elif upcoming:
        lines.append(f"  Free until next class at {upcoming.start.strftime('%H:%M')}")
    elif entries:
        lines.append("  No classes left today.")
    else:
        lines.append("  No classes today.")
    if exams:
        lines.append("")
        lines.append("Exams:")
        for exam in exams:
            lines.append(_exam_line(exam))
    if plan is not None and (plan.sessions or plan.unscheduled or plan.scaled):
        lines.append("")
        lines.append(activity_plan_text(plan))
    if open_ideas:
        lines.append("")
        lines.append(f"🧠 {open_ideas} open idea{'s' if open_ideas != 1 else ''} — /idea tree to view, /inspire to brainstorm.")
    lines.append("")
    lines.append("🧭 /recommend — I'll suggest the best command for right now.")
    return "\n".join(lines)


# --- idea inbox (/ideas · /idea · /inspire) -------------------------------


def _idea_preview(content: str, width: int = 60) -> str:
    """First line of an idea, truncated for list lines."""
    first = content.splitlines()[0].strip() if content else "(photo)"
    if len(first) > width:
        return first[: width - 1] + "…"
    return first


def _idea_icon(status: str) -> str:
    return "🟡" if status == OPEN else "✅"


def _idea_tags_part(tags: list[str]) -> str:
    """Render tags as ' #project #study' (or '' when there are none)."""
    return " " + " ".join(f"#{t}" for t in (tags or [])) if tags else ""


def idea_saved_text(idea_id: int) -> str:
    return f"🧠 Noted — idea #{idea_id}."


def idea_photo_instructions_text() -> str:
    return (
        "📷 Send me the photo — I'll save it as an idea "
        "(its caption becomes the idea text). Send the photo now, or /cancel."
    )


def idea_saved_markup(idea_id: int) -> InlineKeyboardMarkup:
    """One-tap actions on a fresh capture (ADHD: act while the thought is hot)."""
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("📖 View", callback_data=f"idea:view:{idea_id}"),
                InlineKeyboardButton("✏️ Edit", callback_data=f"idea:edit:{idea_id}"),
                InlineKeyboardButton("✅ Done", callback_data=f"idea:done:{idea_id}"),
                InlineKeyboardButton("🗑 Delete", callback_data=f"idea:del:{idea_id}"),
            ]
        ]
    )


def ideas_list_text(
    ideas: list[Idea],
    folder: str | None = None,
    tag: str | None = None,
    subfolders: list[str] | None = None,
) -> str:
    """One folder's (or a tag's, or all) ideas, open first."""
    if not ideas:
        if tag:
            return f"🧠 No ideas tagged #{tag}. Add #hashtags to your ideas to group them."
        if folder:
            base = f"🧠 No ideas in '{folder}' yet — /idea tree shows your folders."
            if subfolders:
                base += " Nested below: " + " · ".join(f"/idea tree {s}" for s in subfolders) + "."
            return base
        return (
            "🧠 No ideas yet. Save one with /idea <text> (or /idea photo) — "
            "or /inspire <topic> to brainstorm."
        )
    open_count = sum(1 for i in ideas if i.status == OPEN)
    if tag:
        header = f"🧠 Brain — #{tag}"
    elif folder:
        header = f"🧠 Brain — {folder}"
    else:
        header = "🧠 Brain"
    lines = [f"{header} · {open_count} open, {len(ideas) - open_count} done"]
    for idea in ideas:
        photo = " 🖼" if idea.photo_file_id else ""
        when = idea.created_at.strftime("%b %d")
        lines.append(
            f"  {_idea_icon(idea.status)} #{idea.id} {_idea_preview(idea.content)}"
            f"{photo}{_idea_tags_part(idea.tags)} — {when}"
        )
    lines.append("")
    lines.append(
        "Actions: /idea <id> · /idea edit <id> <text> · /idea tag <id> #a #b · "
        "/idea done <id> · /idea del <id> · /idea tree for the tree · "
        "/idea folder <id> <path> to file"
    )
    return "\n".join(lines)


def folder_tree_text(tree, inbox_open: int) -> str:
    """The Obsidian-style explorer: Inbox root, then nested folders with
    rolled-up open counts (/ideas with no arguments).

    `tree` is the nested (name, open, done, children) structure from
    logic.folders.build_tree.
    """
    lines = ["🧠 Brain — folder tree"]
    lines.append(f"📁 Inbox · {inbox_open} open")

    def _render(nodes, depth: int) -> None:
        for name, open_count, done_count, kids in nodes:
            count = f"{open_count} open" + (f" ({done_count} done)" if done_count else "")
            if depth == 0:
                lines.append(f"📂 {name} · {count}")
            else:
                lines.append(f"  {'  ' * (depth - 1)}└─ {name} · {count}")
            _render(kids, depth + 1)

    _render(tree, 0)
    lines.append("")
    lines.append(
        "Open: /idea tree inbox or /idea tree <folder> · "
        "File: /idea folder <id> <path> · Tags: /idea tree <#tag>"
    )
    return "\n".join(lines)


def idea_moved_text(idea_id: int, folder: str) -> str:
    """Confirmation after /idea folder — empty folder means the Inbox."""
    if folder:
        return f"📂 Idea #{idea_id} filed under {folder}."
    return f"📂 Idea #{idea_id} moved back to Inbox."


def idea_view_text(idea: Idea) -> str:
    """Full idea, rendered as-is (the user's markdown plan)."""
    lines = [
        f"#{idea.id} · {idea.created_at.strftime('%b %d, %Y')} · {_idea_icon(idea.status)} {idea.status}"
    ]
    if idea.folder:
        lines.append("📁 " + idea.folder)
    if idea.tags:
        lines.append("🏷 " + " ".join(f"#{t}" for t in idea.tags))
    if idea.photo_file_id:
        lines.append("🖼 (photo attached)")
    if idea.content:
        lines.append("")
        lines.append(idea.content)
    return "\n".join(lines)


def idea_view_caption(idea: Idea) -> str:
    """Short caption for a photo idea (Telegram caption limit is 1024)."""
    lines = [
        f"#{idea.id} · {idea.created_at.strftime('%b %d, %Y')} · {_idea_icon(idea.status)} {idea.status}"
    ]
    if idea.folder:
        lines.append("📁 " + idea.folder)
    if idea.tags:
        lines.append("🏷 " + " ".join(f"#{t}" for t in idea.tags))
    if idea.content:
        lines.append("")
        lines.append(idea.content)
    caption = "\n".join(lines)
    return caption[:1020] + ("…" if len(caption) > 1020 else "")


def idea_edit_prompt_text(idea_id: int) -> str:
    return f"✏️ Send me the new text for idea #{idea_id} (or /cancel)."


def idea_edited_text(idea_id: int) -> str:
    return f"✅ Idea #{idea_id} updated."


def idea_status_text(idea_id: int, status: str) -> str:
    if status == DONE:
        return f"✅ Idea #{idea_id} marked done — nice."
    return f"🔄 Idea #{idea_id} reopened."


def idea_delete_confirm_text(idea_id: int) -> str:
    return f"🗑 Delete idea #{idea_id}?"


def idea_delete_confirm_markup(idea_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("Yes, delete", callback_data=f"idea:delyes:{idea_id}"),
                InlineKeyboardButton("Keep it", callback_data=f"idea:delnope:{idea_id}"),
            ]
        ]
    )


def idea_tags_text(idea_id: int, tags: list[str]) -> str:
    if tags:
        return f"🏷 Idea #{idea_id} tagged: " + " ".join(f"#{t}" for t in tags)
    return f"🏷 Idea #{idea_id} tags cleared."


def idea_deleted_text(idea_id: int) -> str:
    return f"🗑 Idea #{idea_id} deleted."

def idea_kept_text(idea_id: int) -> str:
    return f"Kept idea #{idea_id} — it's safe."


def idea_not_found_text(idea_id: int) -> str:
    return f"No idea #{idea_id} — it may have been deleted."


def idea_usage_text() -> str:
    return (
        "Usage:\n"
        "/idea <text...> — add an idea directly\n"
        "/idea <id> — view an idea\n"
        "/idea photo — save the next photo you send as an idea\n"
        "/idea tree — the folder tree of your brain\n"
        "/idea tree inbox — the unfiled ideas at the root\n"
        "/idea tree <folder> — open a folder (e.g. /idea tree projects/app-ideas)\n"
        "/idea tree <#tag> — list only ideas with that tag\n"
        "/idea folder <id> <path> — file an idea (no path = back to Inbox)\n"
        "/idea edit <id> <text...> — rewrite an idea\n"
        "/idea tag <id> <#tags...> — set tags (no tags = clear)\n"
        "/idea done <id> — mark open/done\n"
        "/idea del <id> — delete an idea\n"
        "/idea docs — export all ideas as a markdown plan, grouped by folder\n"
        "/idea vault — download everything as an Obsidian vault (ZIP of .md notes)\n\n"
        "Tip: #hashtags in your idea text become tags automatically — e.g. "
        "'build a pomodoro bot #project'. Messages are only saved when you "
        "use a command — never automatically. Folders work like Obsidian: "
        "'projects/app-ideas' is a folder inside 'projects'."
    )


def docs_empty_text() -> str:
    return "🧠 No ideas yet — nothing to document. Save one with /idea <text>."


def vault_empty_text() -> str:
    return "🧠 No ideas yet — nothing to vault. Save one with /idea <text>."


def inspire_usage_text() -> str:
    return (
        "Usage:\n"
        "/inspire — chunk your open ideas into tiny next steps + related ideas\n"
        "/inspire <#tag> — chunk only the ideas tagged that way\n"
        "/inspire <topic> — brainstorm fresh ideas on a topic\n\n"
        "e.g. /inspire #project  ·  /inspire app ideas for ADHD study tools"
    )


def ideas_docs_markdown(ideas: list[Idea], generated_at: str | None = None) -> str:
    """Compile the brain into a markdown plan document (/docs), grouped by
    folder — the same layout Obsidian shows in its explorer. Inbox first,
    then folders alphabetically; open ideas before done within each folder.
    """
    open_count = sum(1 for i in ideas if i.status == OPEN)
    done_count = len(ideas) - open_count
    lines = ["# 🧠 Lumina Brain — Ideas & Plan", ""]
    lines.append(f"**Open:** {open_count} · **Done:** {done_count}")
    if generated_at:
        lines.append(f"*Generated: {generated_at}*")
    lines.append("")
    groups: dict[str, list[Idea]] = {}
    for idea in ideas:
        groups.setdefault(idea.folder or "", []).append(idea)
    order = sorted(groups, key=lambda folder: (folder != "", folder))  # Inbox first
    for folder in order:
        lines.append(f"## {folder or 'Inbox'}")
        lines.append("")
        group = groups[folder]
        ordered = [i for i in group if i.status == OPEN] + [i for i in group if i.status != OPEN]
        for number, idea in enumerate(ordered, 1):
            lines.append(f"### {number}. {_idea_preview(idea.content, 80)}")
            meta = [f"id: {idea.id}"]
            if idea.tags:
                meta.append("tags: " + ", ".join(f"#{t}" for t in idea.tags))
            meta.append(f"created: {idea.created_at.strftime('%Y-%m-%d')}")
            if idea.status != OPEN:
                meta.append("done")
            lines.append(f"*{'; '.join(meta)}*")
            if idea.photo_file_id:
                lines.append("")
                lines.append("> 📷 photo idea (view it in the chat)")
            if idea.content:
                lines.append("")
                lines.append(idea.content)
            lines.append("")
    return "\n".join(lines)


# --- manual timetable editing (/edit) -------------------------------------


def _disp_width(text: str) -> int:
    """Display width in monospace cells: wide (CJK/emoji) chars cost 2,
    zero-width marks (variation selectors, combining accents) cost 0."""
    width = 0
    for c in text:
        cp = ord(c)
        if 0x0300 <= cp <= 0x036F or 0xFE00 <= cp <= 0xFE0F:
            continue  # combining mark / variation selector — zero width
        width += 2 if cp > 0x2FFF else 1
    return width


def _pad_cell(cell: str, width: int) -> str:
    """Right-pad a cell to `width` display cells (emoji-aware)."""
    return cell + " " * max(0, width - _disp_width(cell))


def _truncate_cell(cell: str, width: int) -> str:
    """Truncate a cell to `width` display cells, ending with '…'."""
    if _disp_width(cell) <= width:
        return cell
    out, used = "", 0
    for c in cell:
        cw = 2 if ord(c) > 0x2FFF else 1
        if used + cw > width - 1:
            break
        out += c
        used += cw
    return out + "…"


_MAX_SUBJECT_WIDTH = 14
_MAX_ROOM_WIDTH = 5
_COLUMN_GAP = 2  # spaces between columns


def _aligned_table(
    headers: tuple[str, ...],
    rows: list[list[str]],
    caps: tuple[int | None, ...] | None = None,
) -> str:
    """A compact aligned table in the shared header-rule style.

    Every line is exactly the same display width, and with `caps` set the
    table stays under ~40 display cells so a phone renders it unwrapped
    (a wide <pre> table wraps into a wall of text and reads slower than a
    plain list). Cells over their cap truncate with '…'.
    """
    if caps is None:
        caps = (None,) * len(headers)
    prepared = [
        [
            _truncate_cell(cell, caps[i]) if caps[i] else cell
            for i, cell in enumerate(row)
        ]
        for row in rows
    ]
    widths = [
        max(_disp_width(header), *(_disp_width(row[i]) for row in prepared))
        for i, header in enumerate(headers)
    ]
    gap = " " * _COLUMN_GAP
    lines = [
        gap.join(_pad_cell(h, w) for h, w in zip(headers, widths)),
        gap.join("─" * w for w in widths),
    ]
    for row in prepared:
        lines.append(gap.join(_pad_cell(c, w) for c, w in zip(row, widths)))
    return "\n".join(lines)


def _timetable_table(slots: list[TimetableSlot]) -> str:
    """The week as a compact, aligned table (sorted by day then start)."""
    rows = []
    for slot in slots:
        subject = slot.subject.name
        if slot.is_lab:
            subject += " 🧪"
        rows.append(
            [
                # Enum values are uppercase full names ("MONDAY") — title()
                # then the first 3 letters gives the standard abbreviation.
                slot.day_of_week.value.title()[:3],
                f"{slot.start_time.strftime('%H:%M')}-{slot.end_time.strftime('%H:%M')}",
                subject,
                slot.room_number or "—",
            ]
        )
    return _aligned_table(
        ("Day", "Time", "Subject", "Room"),
        rows,
        caps=(None, None, _MAX_SUBJECT_WIDTH, _MAX_ROOM_WIDTH),
    )


def timetable_text(slots: list[TimetableSlot]) -> str:
    """The full weekly timetable as a monospace <pre> table (HTML parse mode).

    Only this message uses parse_mode=HTML in the bot — the <pre> block is
    the one place a real aligned table survives in Telegram chat. The table
    body is HTML-escaped so subject/room text can never break the markup.
    """
    if not slots:
        return "📅 No timetable slots yet. Use /timetable scan to import from a photo, or /timetable edit to add one."
    return "<pre>" + html.escape(_timetable_table(slots)) + "</pre>"


def timetable_view_text(
    slots: list[TimetableSlot], usage: str | None = None
) -> str:
    """The full /timetable message: the <pre> table plus the usage hint.

    The whole message is HTML-safe (the table is pre-escaped, the usage
    hint is escaped here) so the handler can send it with parse_mode=HTML.
    """
    text = timetable_text(slots)
    if usage:
        text += "\n\n" + html.escape(usage)
    return text


def edit_usage_text() -> str:
    return (
        "Usage:\n"
        "/timetable — list the whole week\n"
        "/timetable edit <day> <HH:MM-HH:MM> <subject> [room] — set/replace a slot\n"
        "  e.g. /timetable edit mon 09:00-09:55 DBMS R-101\n"
        "/timetable del <day> <HH:MM> — delete a slot\n"
        "/timetable clear — delete the whole timetable\n"
        "Days: mon tue wed thu fri sat sun"
    )


def edit_ok_text(day: DayOfWeek, start: time, end: time, subject: str, room: str | None) -> str:
    room_txt = f" @ {room}" if room else ""
    return (
        f"✅ {day.value.title()}: {start.strftime('%H:%M')}-{end.strftime('%H:%M')} "
        f"{subject}{room_txt} set."
    )


def edit_deleted_text(day: DayOfWeek, start: time) -> str:
    return f"🗑 Removed the {day.value.title()} {start.strftime('%H:%M')} slot."


def edit_not_found_text(day: DayOfWeek, start: time) -> str:
    return f"No slot at {day.value.title()} {start.strftime('%H:%M')} — nothing removed."


def edit_cleared_text(count: int) -> str:
    return f"🗑 Cleared the timetable ({count} slots removed)."


# --- exams (/exam) ---------------------------------------------------------


def exam_usage_text() -> str:
    return (
        "Usage:\n"
        "/academic exam — list exams with countdowns\n"
        "/academic exam add <subject> <YYYY-MM-DD> [label] — add an exam\n"
        "  e.g. /academic exam add DBMS 2026-11-10 Endsem\n"
        "/academic exam del <subject> [label] — remove an exam"
    )


def exam_added_text(subject: str, exam_date: date, label: str | None) -> str:
    label_txt = f" ({label})" if label else ""
    return f"✅ Added {subject}{label_txt} on {exam_date.strftime('%b %d, %Y')}."


def exam_removed_text(subject: str) -> str:
    return f"🗑 Removed exams for {subject}."


def exam_list_text(exams: list[ExamCountdown]) -> str:
    if not exams:
        return (
            "No exams on the list. Add one with "
            "/academic exam add <subject> <YYYY-MM-DD> [label]."
        )
    lines = ["📝 Exams:"]
    for exam in exams:
        lines.append(_exam_line(exam))
    return "\n".join(lines)


# --- academic calendar (/calendar) ------------------------------------------


def calendar_usage_text() -> str:
    return (
        "Usage:\n"
        "/academic calendar — upcoming events\n"
        "/academic calendar add <YYYY-MM-DD> <title> — add an event\n"
        "  e.g. /academic calendar add 2026-08-15 Independence Day\n"
        "/academic calendar del <YYYY-MM-DD> [title] — remove an event\n"
        "/academic calendar scan — import a photo of your academic calendar"
    )


_CALENDAR_ICON = {"HOLIDAY": "🎉", "EXAM": "📝", "OTHER": "📌"}


def calendar_added_text(title: str, event_date: date, kind: str) -> str:
    """Takes primitives (not the ORM row) so rendering stays pure."""
    icon = _CALENDAR_ICON.get(kind, "📌")
    return f"✅ {icon} {title} on {event_date.strftime('%b %d, %Y')} ({kind})."


def calendar_removed_text(event_date: date, title: str | None) -> str:
    if title:
        return f"🗑 Removed '{title}' on {event_date.isoformat()}."
    return f"🗑 Removed the event on {event_date.isoformat()}."


def calendar_not_found_text(event_date: date, title: str | None) -> str:
    if title:
        return f"No event '{title}' on {event_date.isoformat()}."
    return f"No event on {event_date.isoformat()}."


def calendar_list_text(events: list[CalendarEvent]) -> str:
    if not events:
        return "No upcoming events. Add one with /academic calendar add <YYYY-MM-DD> <title>."
    lines = ["📅 Academic calendar:"]
    for event in events:
        icon = _CALENDAR_ICON.get(event.kind, "📌")
        lines.append(f"  {icon} {event.event_date.strftime('%b %d')} — {event.title}")
    return "\n".join(lines)


def calendar_scan_instructions_text() -> str:
    return (
        "📷 Send me a photo of your academic calendar (holidays, exam dates, "
        "special days) — I'll read it with a vision model and let you confirm "
        "before anything is added. Send the photo now."
    )


def calendar_scan_preview_text(events: tuple[ParsedCalendarEvent, ...]) -> str:
    lines = ["📋 I read these events from your photo:"]
    for event in events:
        icon = _CALENDAR_ICON.get(event.kind, "📌")
        lines.append(
            f"  {icon} {event.event_date.strftime('%b %d, %Y')} — {event.title} ({event.kind})"
        )
    lines.append("")
    lines.append("Add them?")
    return "\n".join(lines)


def calendar_scan_preview_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("✅ Add all", callback_data="calscan:apply")],
            [
                InlineKeyboardButton("↩ Retry (new photo)", callback_data="calscan:retry"),
                InlineKeyboardButton("❌ Cancel", callback_data="calscan:cancel"),
            ],
        ]
    )


def calendar_scan_applied_text(added: int, skipped: int) -> str:
    skipped_txt = f" · {skipped} duplicates skipped" if skipped else ""
    return f"✅ Added {added} events to your calendar.{skipped_txt}"


# --- syllabus coverage (/syllabus) ------------------------------------------


def syllabus_usage_text() -> str:
    return (
        "Usage:\n"
        "/academic syllabus — coverage for all subjects\n"
        "/academic syllabus <subject> <covered>/<total> — set progress\n"
        "  e.g. /academic syllabus DBMS 18/25"
    )


def syllabus_set_text(name: str, snapshot: CoverageSnapshot) -> str:
    return (
        f"✅ {name} syllabus: {snapshot.covered}/{snapshot.total} "
        f"({snapshot.percentage:.0f}%) — {snapshot.status}."
    )


_SYLLABUS_STATUS_ICON = {"AHEAD": "🟢", "ON_TRACK": "🟡", "BEHIND": "🔴"}


def _html_safe(text: str) -> str:
    """Escape text so it survives Telegram's HTML parse mode.

    Every part of a message sent with parse_mode='HTML' must go through
    this (or be an already-escaped <pre> block) — a stray '<' would make
    Telegram reject the whole message.
    """
    return html.escape(text)


def syllabus_list_text(rows: list[tuple]) -> str:
    """Syllabus coverage as a compact <pre> table (HTML parse mode).

    Returns HTML-safe text in every case (the empty state is escaped), so
    callers can always send it with parse_mode='HTML' — including inside
    the /academic overview message. Status words become one-glance dots
    (🟢 AHEAD · 🟡 ON_TRACK · 🔴 BEHIND).
    """
    if not rows:
        return _html_safe(
            "No syllabus coverage set. Use /academic syllabus <subject> <covered>/<total>."
        )
    table_rows = [
        [
            subject.name,
            str(snapshot.covered),
            str(snapshot.total),
            f"{snapshot.percentage:.0f}%",
            _SYLLABUS_STATUS_ICON.get(snapshot.status, "·"),
        ]
        for subject, snapshot in rows
    ]
    table = _aligned_table(
        ("Subject", "Done", "Total", "Pct", "Status"),
        table_rows,
        caps=(12, None, None, None, None),
    )
    return "📚 Syllabus coverage:\n" + "<pre>" + _html_safe(table) + "</pre>"


# --- weekly digest (/digest) ------------------------------------------------


def weekly_digest_text(digest: WeeklyDigest) -> str:
    lines = [
        f"📊 Weekly digest — {digest.week_start.strftime('%b %d')} – "
        f"{digest.week_end.strftime('%b %d')}",
        "",
        "This week:",
    ]
    any_scheduled = any(s.scheduled > 0 for s in digest.subjects)
    if not any_scheduled:
        lines.append("  No classes scheduled.")
    for s in digest.subjects:
        if not s.scheduled:
            continue
        if s.present or s.absent:
            pct = s.present / (s.present + s.absent) * 100
            lines.append(
                f"  {s.name}: {s.scheduled} classes · {s.present} present / "
                f"{s.absent} absent ({pct:.0f}%) {bar(pct)}"
            )
        else:
            lines.append(f"  {s.name}: {s.scheduled} classes · not logged")
    at_risk = [r for r in digest.risk if r.snapshot.tier in (RiskTier.WARNING, RiskTier.CRITICAL)]
    if at_risk:
        lines.append("")
        lines.append("Risk:")
        for r in at_risk:
            lines.append(
                f"  {TIER_ICON[r.snapshot.tier]} {r.name}: "
                f"{r.snapshot.percentage:.1f}% {bar(r.snapshot.percentage)}"
            )
    lines.append("")
    lines.append("Next week:")
    if digest.next_week_total:
        busy = (
            f" · busiest {digest.next_week_busiest[0]} ({digest.next_week_busiest[1]})"
            if digest.next_week_busiest
            else ""
        )
        lines.append(f"  {digest.next_week_total} classes{busy}")
    else:
        lines.append("  No classes scheduled.")
    if digest.upcoming_events:
        lines.append("")
        lines.append("Upcoming:")
        for event in digest.upcoming_events[:5]:
            icon = _CALENDAR_ICON.get(event.kind, "📌")
            lines.append(f"  {icon} {event.event_date.strftime('%b %d')} — {event.title}")
    return "\n".join(lines)


# --- export -----------------------------------------------------------------


def export_empty_text() -> str:
    return "No attendance logged yet — nothing to export."


# --- onboarding (/start first run · /setup wizard) --------------------------

# Text/markup builders are keyed by step name; the wizard's presentation
# order lives in bot/onboarding.py (STEPS).


def onboarding_intro_text() -> str:
    return (
        "I'm new here and my memory is empty. Let's set me up so I can plan "
        "your days, watch attendance risk, and dig into your facts.\n\n"
        "It's a quick wizard — 4 steps, only your timetable is mandatory. "
        "You can also skip optional steps now and add them later."
    )


def onboarding_step_text(step: str) -> str:
    if step == "timetable":
        return (
            "Step 1 of 4 — 📅 Your timetable (required)\n\n"
            "Lumina runs on your weekly classes. Add them one of two ways:\n\n"
            "  1. 📷 Snap a photo of your timetable:\n"
            "     /scan — then send the picture.\n"
            "  2. ⌨️ Add classes by hand:\n"
            "     /timetable edit — then follow the prompts.\n\n"
            "Add at least one subject with its weekly classes, then tap "
            "“I've set my timetable”."
        )
    if step == "targets":
        return (
            "Step 2 of 4 — 🎯 Attendance targets (optional)\n\n"
            "I track attendance risk for every subject against a target. "
            "The default is 75% — keep it, or set a custom target for all "
            "your subjects (e.g. 80% for competitive-exam prep)."
        )
    if step == "goals":
        return (
            "Step 3 of 4 — ⏱ Daily goals (optional)\n\n"
            "Daily goals tell me how much time to spend on each activity so "
            "I can build a daily plan.\n\n"
            "  /goal add <name> <minutes>\n\n"
            "  Example: /goal add DSA 180\n\n"
            "Add a goal or two, then tap “Done”. Prefer to skip? Tap “Skip”."
        )
    if step == "academic":
        return (
            "Step 4 of 4 — 📌 Exams & calendar (optional)\n\n"
            "I'll count down to your exams and watch for clashes once I know "
            "the dates:\n\n"
            "  /academic exam add — exam countdown\n"
            "  /academic calendar add — holidays, events, deadlines\n\n"
            "Add any that matter, then tap “Done”. Or tap “Skip” — you can "
            "add them anytime with /academic."
        )
    raise ValueError(f"Unknown onboarding step: {step!r}")


def onboarding_step_markup(step: str) -> InlineKeyboardMarkup:
    if step == "timetable":
        rows = [
            [InlineKeyboardButton("✓ I've set my timetable", callback_data="onb:done:timetable")]
        ]
    elif step == "targets":
        rows = [
            [
                InlineKeyboardButton("75% — keep default", callback_data="onb:target:keep"),
                InlineKeyboardButton("Custom…", callback_data="onb:target:custom"),
            ],
            [InlineKeyboardButton("Skip →", callback_data="onb:skip:targets")],
        ]
    else:
        rows = [
            [
                InlineKeyboardButton("✓ Done", callback_data=f"onb:done:{step}"),
                InlineKeyboardButton("Skip →", callback_data=f"onb:skip:{step}"),
            ]
        ]
    return InlineKeyboardMarkup(rows)


def onboarding_verify_fail_text(step: str) -> str:
    if step == "timetable":
        return (
            "I don't see any classes yet. 📷 Send a timetable photo with "
            "/scan, or add classes with /timetable edit — then tap the "
            "button again."
        )
    if step == "goals":
        return (
            "I don't see any daily goals yet. Add one with\n"
            "  /goal add <name> <minutes>\n"
            "then tap “Done” again — or tap “Skip” to move on."
        )
    if step == "academic":
        return (
            "I don't see any exams or calendar events yet. Add them with\n"
            "  /academic exam add\n"
            "  /academic calendar add\n"
            "then tap “Done” again — or tap “Skip” to move on."
        )
    raise ValueError(f"Unknown onboarding step: {step!r}")


def onboarding_custom_target_prompt_text() -> str:
    return (
        "Send one number between 1 and 100 — I'll use it as the attendance "
        "target for every subject.\n\n"
        "  Example: 80\n\n"
        "Or tap /cancel to abort."
    )


def onboarding_target_set_text(target: float) -> str:
    return f"🎯 Done — attendance target set to {target:.0f}% for all subjects."


def onboarding_done_text() -> str:
    return (
        "✅ All set — I'm ready to go!\n\n"
        "From now on /start opens your dashboard. Here's what I can do:"
    )

