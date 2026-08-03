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
from models.bot import BotState, InteractionLog
from services.activity_service import plan_for_day
from services.attendance_service import risk_report
from services.timetable_service import entries_for_date, slots_for_entries, weekday_for_date

PROACTIVE_DAILY_BUDGET = 2
NO_NUDGE_AFTER = dtime(21, 0)
RISK_ALERT_WINDOW = (dtime(8, 0), dtime(9, 0))
WEEKLY_DIGEST_WINDOW = (dtime(19, 0), dtime(19, 5))  # Sunday evening
GAP_MIN_MINUTES = 30
PROMPT_WINDOW_MINUTES = 10
SUGGESTED_GOALS = ["DSA practice", "Japanese", "revision"]

EVENT_ATTENDANCE_PROMPT = "attendance_prompt"
EVENT_GAP_NUDGE = "gap_nudge"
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
class GapNudge:
    day: date
    start: dtime
    end: dtime
    duration_minutes: int
    following_subject: str | None
    suggestion: str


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


def mark_nudge_sent(db: Session, nudge: GapNudge) -> None:
    _mark_event(
        db, EVENT_GAP_NUDGE, f"{nudge.day.isoformat()}|{nudge.start.strftime('%H:%M')}"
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


def due_gap_nudges(db: Session, now: datetime) -> list[GapNudge]:
    """Nudge for the current gap if it's >= 30 min, within discipline, budget ok."""
    today = now.date()
    if not _discipline_allows(db, now) or not _budget_ok(db, today):
        return []
    entries = entries_for_date(db, today)
    slots = slots_for_entries(entries)
    for gap in find_gaps(slots, min_gap_minutes=GAP_MIN_MINUTES):
        if not (gap.start <= now.time() < gap.end):
            continue
        key = f"{today.isoformat()}|{gap.start.strftime('%H:%M')}"
        if _has_event(db, EVENT_GAP_NUDGE, key):
            continue
        following = next((e for e in entries if e.start == gap.end), None)
        # Prefer a scheduled activity session that starts inside this gap
        # (Slice H) — the nudge then says exactly what to do, not a guess.
        suggestion = SUGGESTED_GOALS[gap.start.hour % len(SUGGESTED_GOALS)]
        # Only suggest a session that hasn't already ended — a nudge at 10:35
        # must not recommend the 10:00-10:30 Japanese session.
        session = next(
            (
                s
                for s in plan_for_day(db, today).sessions
                if gap.start <= s.start < gap.end and s.end > now.time()
            ),
            None,
        )
        if session is not None:
            suggestion = f"{session.activity} ({format_minutes(session.minutes)})"
        return [
            GapNudge(
                day=today,
                start=gap.start,
                end=gap.end,
                duration_minutes=gap.duration_minutes,
                following_subject=following.subject if following else None,
                suggestion=suggestion,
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
