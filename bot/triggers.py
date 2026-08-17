"""Deterministic proactive triggers for the bot.

Pure computation over a DB session — no Telegram calls. Nudge discipline
(design.md §17.3) lives here: silent mode, no nudges after 21:00, and a
daily proactive budget. The runner in bot/main.py turns the returned specs
into messages.

Scope of discipline: silent mode and the 21:00 cutoff gate *nudges* (gap
nudges, risk alert). Attendance prompts are functional interactions — they
fire regardless, because logging attendance is the one-tap contract (§17.1).

The LLM is not involved and never will be (Slice E explains, it doesn't
decide).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time as dtime

from sqlalchemy.orm import Session

from app.time import now as local_now
from logic.attendance import RiskTier
from logic.gaps import find_gaps
from logic.scheduling import format_minutes
from models.academic import AttendanceLog, TimetableSlot
from models.bot import BotState, GapPlan, InteractionLog
from services.activity_service import plan_for_day
from services.attendance_service import risk_report
from services.timetable_service import entries_for_date, slots_for_entries, weekday_for_date

PROACTIVE_DAILY_BUDGET = 2
NO_NUDGE_AFTER = dtime(21, 0)
RISK_ALERT_WINDOW = (dtime(8, 0), dtime(9, 0))
# Sunday evening. Wider than the 15-min trigger interval so a tick is
# guaranteed to land inside the window (5 min would be missable).
WEEKLY_DIGEST_WINDOW = (dtime(19, 0), dtime(19, 20))
GAP_MIN_MINUTES = 30
# Attendance-prompt window, minutes after a class ends. Must be ≥ the trigger
# loop interval (bot/main.py TRIGGER_INTERVAL_SECONDS = 15 min) so a tick is
# guaranteed to land inside the window and no prompt is ever missed.
PROMPT_WINDOW_MINUTES = 25
GAP_PLAN_REMIND_REMAINING_MINUTES = 15  # quote the plan back with ~15 min left

EVENT_ATTENDANCE_PROMPT = "attendance_prompt"
EVENT_GAP_NUDGE = "gap_nudge"  # also the budget marker for plan reminders
EVENT_GAP_PLAN_ASK = "gap_plan_ask"
EVENT_RISK_ALERT = "risk_alert"
EVENT_WEEKLY_DIGEST = "weekly_digest"

PROACTIVE_EVENT_TYPES = (EVENT_GAP_NUDGE, EVENT_RISK_ALERT)

SILENT_SETTING_KEY = "silent"


@dataclass(frozen=True)
class AttendancePrompt:
    subject_code: str
    subject_name: str
    start: dtime
    end: dtime
    day: date


@dataclass(frozen=True)
class GapPlanAsk:
    """The one-time question for the current gap: what will YOU do in it?

    The ask is a functional interaction (needs the user's input), so it is
    gated by silent mode and the 21:00 cutoff but NOT by the daily proactive
    budget — the mid-gap reminder is the budgeted nudge.
    """

    day: date
    start: dtime
    end: dtime
    duration_minutes: int
    following_subject: str | None
    hint: str | None  # the scheduled activity session in this gap, if any


@dataclass(frozen=True)
class GapPlanReminder:
    """Quote the user's own plan back when their gap is nearly over.

    Only fires for gaps the user actually committed a plan to, and counts
    against the daily proactive budget (EVENT_GAP_NUDGE marker).
    """

    day: date
    start: dtime
    end: dtime
    remaining_minutes: int
    following_subject: str | None
    plan_text: str


@dataclass(frozen=True)
class RiskAlert:
    day: date


@dataclass(frozen=True)
class WeeklyDigestTrigger:
    day: date


# --- event helpers ---------------------------------------------------------


def _has_event(db: Session, event_type: str, key: str) -> bool:
    return (
        db.query(InteractionLog.id).filter_by(event_type=event_type, key=key).first()
        is not None
    )


def _mark_event(db: Session, event_type: str, key: str) -> None:
    if not _has_event(db, event_type, key):
        # Local wall-clock so the daily-budget window (which is computed from
        # the same local clock) never miscounts near midnight.
        db.add(InteractionLog(event_type=event_type, key=key, created_at=local_now()))
        db.commit()


def mark_prompt_sent(db: Session, prompt: AttendancePrompt) -> None:
    _mark_event(
        db,
        EVENT_ATTENDANCE_PROMPT,
        f"{prompt.day.isoformat()}|{prompt.subject_code}|{prompt.end.strftime('%H:%M')}",
    )


def mark_plan_ask_sent(db: Session, ask: GapPlanAsk) -> None:
    """Dedupe the ask: one per gap, regardless of the proactive budget."""
    _mark_event(
        db, EVENT_GAP_PLAN_ASK, f"{ask.day.isoformat()}|{ask.start.strftime('%H:%M')}"
    )


def mark_plan_reminded(db: Session, reminder: GapPlanReminder) -> None:
    """Record the reminder: flag the plan row AND mark the budget event.

    The EVENT_GAP_NUDGE marker is what counts toward the daily proactive
    budget (PROACTIVE_EVENT_TYPES) — the reminder is the budgeted nudge.
    """
    plan = (
        db.query(GapPlan)
        .filter(GapPlan.day == reminder.day, GapPlan.gap_start == reminder.start)
        .first()
    )
    if plan is not None:
        plan.reminded = True
        db.commit()
    _mark_event(
        db, EVENT_GAP_NUDGE, f"{reminder.day.isoformat()}|{reminder.start.strftime('%H:%M')}"
    )


def mark_alert_sent(db: Session, alert: RiskAlert) -> None:
    _mark_event(db, EVENT_RISK_ALERT, alert.day.isoformat())


def mark_digest_sent(db: Session, trigger: WeeklyDigestTrigger) -> None:
    _mark_event(db, EVENT_WEEKLY_DIGEST, trigger.day.isoformat())


# --- settings --------------------------------------------------------------


def silent_mode(db: Session) -> bool:
    row = db.get(BotState, SILENT_SETTING_KEY)
    return row is not None and row.value == "on"


def set_silent_mode(db: Session, enabled: bool) -> None:
    row = db.get(BotState, SILENT_SETTING_KEY)
    value = "on" if enabled else "off"
    if row is None:
        db.add(BotState(key=SILENT_SETTING_KEY, value=value))
    else:
        row.value = value
    db.commit()


# --- discipline ------------------------------------------------------------


def _proactive_count_today(db: Session, today: date) -> int:
    start = datetime.combine(today, dtime.min)
    end = datetime.combine(today, dtime.max)
    return (
        db.query(InteractionLog.id)
        .filter(InteractionLog.event_type.in_(PROACTIVE_EVENT_TYPES))
        .filter(InteractionLog.created_at >= start, InteractionLog.created_at <= end)
        .count()
    )


def _discipline_allows(db: Session, now: datetime) -> bool:
    return not silent_mode(db) and now.time() < NO_NUDGE_AFTER


def _budget_ok(db: Session, today: date) -> bool:
    return _proactive_count_today(db, today) < PROACTIVE_DAILY_BUDGET


# --- triggers --------------------------------------------------------------


def due_attendance_prompts(
    db: Session, now: datetime, window_minutes: int = PROMPT_WINDOW_MINUTES
) -> list[AttendancePrompt]:
    """Classes that ended within the window, not yet logged and not yet prompted."""
    today = now.date()
    weekday = weekday_for_date(today)
    prompts: list[AttendancePrompt] = []
    rows = (
        db.query(TimetableSlot)
        .join(TimetableSlot.subject)
        .filter(TimetableSlot.day_of_week == weekday)
        .order_by(TimetableSlot.start_time)
        .all()
    )
    for row in rows:
        end = datetime.combine(today, row.end_time)
        elapsed_minutes = (now - end).total_seconds() / 60
        if not 0 <= elapsed_minutes <= window_minutes:
            continue
        already_logged = (
            db.query(AttendanceLog.id).filter_by(subject_id=row.subject_id, date=today).first()
        )
        if already_logged:
            continue
        key = f"{today.isoformat()}|{row.subject.code}|{row.end_time.strftime('%H:%M')}"
        if _has_event(db, EVENT_ATTENDANCE_PROMPT, key):
            continue
        prompts.append(
            AttendancePrompt(
                subject_code=row.subject.code,
                subject_name=row.subject.name,
                start=row.start_time,
                end=row.end_time,
                day=today,
            )
        )
    return prompts


def due_gap_plan_asks(db: Session, now: datetime) -> list[GapPlanAsk]:
    """Ask the user for THEIR plan for the current gap (>= 30 min).

    One ask per gap (deduped). Self-generated plans beat suggestions
    (Gollwitzer & Sheeran, 2006) — so instead of telling the user what to
    do, the bot asks. The scheduled activity (Slice H) is carried as a
    `hint`, not a suggestion.
    """
    today = now.date()
    if not _discipline_allows(db, now):
        return []
    entries = entries_for_date(db, today)
    slots = slots_for_entries(entries)
    for gap in find_gaps(slots, min_gap_minutes=GAP_MIN_MINUTES):
        if not (gap.start <= now.time() < gap.end):
            continue
        key = f"{today.isoformat()}|{gap.start.strftime('%H:%M')}"
        if _has_event(db, EVENT_GAP_PLAN_ASK, key):
            continue
        following = next((e for e in entries if e.start == gap.end), None)
        hint = None
        session = next(
            (
                s
                for s in plan_for_day(db, today).sessions
                if gap.start <= s.start < gap.end
            ),
            None,
        )
        if session is not None:
            hint = f"{session.activity} ({format_minutes(session.minutes)})"
        return [
            GapPlanAsk(
                day=today,
                start=gap.start,
                end=gap.end,
                duration_minutes=gap.duration_minutes,
                following_subject=following.subject if following else None,
                hint=hint,
            )
        ]
    return []


def due_gap_plan_reminders(db: Session, now: datetime) -> list[GapPlanReminder]:
    """Quote the user's own plan back when their gap is nearly over.

    Only for gaps the user actually committed a plan to; fires once, when
    <= GAP_PLAN_REMIND_REMAINING_MINUTES remain. This is the budgeted nudge
    (discipline + budget), the payoff of the commitment.
    """
    today = now.date()
    if not _discipline_allows(db, now) or not _budget_ok(db, today):
        return []
    plans = (
        db.query(GapPlan)
        .filter(GapPlan.day == today, GapPlan.reminded.is_(False))
        .order_by(GapPlan.gap_start)
        .all()
    )
    entries = entries_for_date(db, today)
    for plan in plans:
        start_dt = datetime.combine(today, plan.gap_start)
        end_dt = datetime.combine(today, plan.gap_end)
        if not (start_dt <= now < end_dt):
            continue  # gap not started or already over
        remaining = int((end_dt - now).total_seconds() // 60)
        if remaining > GAP_PLAN_REMIND_REMAINING_MINUTES:
            continue  # too early
        key = f"{today.isoformat()}|{plan.gap_start.strftime('%H:%M')}"
        if _has_event(db, EVENT_GAP_NUDGE, key):
            continue  # already nudged (paranoia — reminded flag handles it)
        following = next((e for e in entries if e.start == plan.gap_end), None)
        return [
            GapPlanReminder(
                day=today,
                start=plan.gap_start,
                end=plan.gap_end,
                remaining_minutes=remaining,
                following_subject=following.subject if following else None,
                plan_text=plan.plan_text,
            )
        ]
    return []


def due_risk_alert(db: Session, now: datetime) -> list[RiskAlert]:
    """Morning attendance digest (once per day) for WARNING/CRITICAL subjects."""
    today = now.date()
    if not RISK_ALERT_WINDOW[0] <= now.time() <= RISK_ALERT_WINDOW[1]:
        return []
    if not _discipline_allows(db, now) or not _budget_ok(db, today):
        return []
    at_risk = [s for s in risk_report(db) if s.snapshot.tier in (RiskTier.WARNING, RiskTier.CRITICAL)]
    if not at_risk:
        return []
    if _has_event(db, EVENT_RISK_ALERT, today.isoformat()):
        return []
    return [RiskAlert(day=today)]


def due_weekly_digest(db: Session, now: datetime) -> list[WeeklyDigestTrigger]:
    """Sunday-evening week-in-review, once per week.

    Gated by silent mode and the window, but NOT by the daily proactive
    budget — a weekly recap is a different cadence, and missing it because
    two nudges already fired today would be wrong.
    """
    today = now.date()
    if today.isoweekday() != 7:  # Sunday
        return []
    if not WEEKLY_DIGEST_WINDOW[0] <= now.time() <= WEEKLY_DIGEST_WINDOW[1]:
        return []
    if not _discipline_allows(db, now):
        return []
    if _has_event(db, EVENT_WEEKLY_DIGEST, today.isoformat()):
        return []
    return [WeeklyDigestTrigger(day=today)]
