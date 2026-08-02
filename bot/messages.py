"""Pure message formatting + inline keyboard builders for the bot.

No network, no DB — everything here is deterministic and testable.
"""

from __future__ import annotations

from datetime import date, time

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from logic.attendance import RiskTier
from logic.gaps import Gap
from logic.scan import ParsedTimetable
from services.attendance_service import SubjectRisk
from services.scan_service import ScanPreview, ScanResult
from services.timetable_service import TimetableEntry

TIER_ICON = {
    RiskTier.SAFE: "🟢",
    RiskTier.WARNING: "🟡",
    RiskTier.CRITICAL: "🔴",
}

WELCOME_TEXT = (
    "👋 Welcome to Lumina — your agentic academic OS.\n\n"
    "Commands:\n"
    "/report — attendance risk report\n"
    "/status — today's classes, gaps, and right-now status\n"
    "/silent on|off — pause or resume proactive nudges\n"
    "/scan — import your weekly timetable from a photo\n"
    "/ask <question> — read-only Q&A from your computed facts\n\n"
    "I'll nudge you after classes to log attendance (one tap), suggest "
    "what to do in free gaps, and warn you before attendance risk becomes a problem."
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


def gap_nudge_text(gap: Gap, following_subject: str | None, suggestion: str) -> str:
    until = (
        f" until {following_subject} at {gap.end.strftime('%H:%M')}"
        if following_subject
        else ""
    )
    return f"You have a {gap.duration_minutes}-minute gap{until}. Want to do {suggestion}?"


def gap_nudge_markup(day: date, start: time) -> InlineKeyboardMarkup:
    key = f"gap:{day.isoformat()}:{start.strftime('%H:%M')}"
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("▶ Start now", callback_data=f"{key}:DO")],
            [InlineKeyboardButton("Skip", callback_data=f"{key}:SKIP")],
        ]
    )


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


def risk_alert_text(subjects: list[SubjectRisk]) -> str:
    lines = ["⚠️ Attendance alert:"]
    for entry in subjects:
        snap = entry.snapshot
        lines.append(
            f"{TIER_ICON[snap.tier]} {entry.name}: {snap.percentage:.1f}% "
            f"({snap.present}/{snap.total})"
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
            f"({snap.present}/{snap.total}) · bunk {snap.bunk_allowance} · "
            f"recover {snap.recovery_classes} · skip 1 → {snap.recovery_if_skip_next}"
        )
    return "\n".join(lines)


def day_status_text(
    entries: list[TimetableEntry],
    gaps: list[Gap],
    now: time,
    in_class: TimetableEntry | None,
    current_gap: Gap | None,
    upcoming: TimetableEntry | None,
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
    return "\n".join(lines)
