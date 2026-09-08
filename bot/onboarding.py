"""Durable onboarding state + step logic for the setup wizard.

The wizard walks four steps in order: timetable (required), attendance
targets, daily goals, exams & calendar. Progress is persisted in bot_state
so a partially-completed setup survives a bot restart — /start resumes the
first step that still needs the user's attention, and /setup restarts the
wizard from scratch (data already added is kept; it just gets re-offered).

Completion of each step is *verified against the DB* (deterministic core),
not taken on trust from a button tap:

- timetable  → has_timetable(): ≥1 subject with ≥1 weekly slot
- targets    → the user explicitly chose a target (target_done)
- goals      → ≥1 daily activity, or the step was skipped
- academic   → ≥1 exam or calendar event, or the step was skipped

The attendance-target step has no other in-product UI today (subjects are
created with a 75% default), so the wizard is the place a user sets it:
either tap the keep-75 button or arm a custom capture for a plain number.

State is a small JSON blob under one BotState key. The only in-memory bit
is the armed custom-target capture (same tradeoff as idea_flow: lost on
restart, harmless — nothing was written).
"""

from __future__ import annotations

import json

from sqlalchemy.orm import Session

from models.activity import DailyActivity
from models.academic import Exam, TimetableSlot
from models.bot import BotState
from models.calendar import CalendarEvent

ONBOARDING_KEY = "onboarding:state"

# Presentation order of the wizard.
STEPS = ("timetable", "targets", "goals", "academic")
# Steps a user cannot skip past without the data existing.
REQUIRED_STEPS = ("timetable",)


def _default_state() -> dict:
    return {"finished": False, "skipped": [], "target_done": False}


def read(db: Session) -> dict | None:
    """The persisted wizard state, or None when onboarding never started."""
    row = db.get(BotState, ONBOARDING_KEY)
    if row is None:
        return None
    try:
        state = json.loads(row.value)
    except (ValueError, TypeError):
        return _default_state()
    if not isinstance(state, dict):
        return _default_state()
    merged = _default_state()
    merged.update(state)
    return merged


def write(db: Session, state: dict) -> None:
    row = db.get(BotState, ONBOARDING_KEY)
    if row is None:
        db.add(BotState(key=ONBOARDING_KEY, value=json.dumps(state)))
    else:
        row.value = json.dumps(state)
    db.commit()


def begin(db: Session) -> None:
    """(Re)start the wizard: nothing finished, nothing skipped, target unset."""
    write(db, _default_state())


def finish(db: Session, state: dict) -> None:
    state["finished"] = True
    write(db, state)


def set_up(db: Session) -> None:
    """Record setup as complete (used when a populated DB was never onboarded)."""
    state = _default_state()
    state["finished"] = True
    write(db, state)



def mark_skipped(db: Session, state: dict, step: str) -> None:
    if step not in state["skipped"]:
        state["skipped"].append(step)
    write(db, state)


def mark_target_done(db: Session, state: dict) -> None:
    state["target_done"] = True
    write(db, state)


# --- per-step verification (deterministic, DB-backed) ----------------------


def has_timetable(db: Session) -> bool:
    return db.query(TimetableSlot.id).first() is not None


def has_goals(db: Session) -> bool:
    return db.query(DailyActivity.id).first() is not None


def has_academic(db: Session) -> bool:
    return (
        db.query(Exam.id).first() is not None
        or db.query(CalendarEvent.id).first() is not None
    )


def step_satisfied(db: Session, state: dict, step: str) -> bool:
    if step == "timetable":
        return has_timetable(db)
    if step == "targets":
        return bool(state.get("target_done")) or step in state.get("skipped", [])
    if step == "goals":
        return has_goals(db) or step in state.get("skipped", [])
    if step == "academic":
        return has_academic(db) or step in state.get("skipped", [])
    return False


def next_step(db: Session, state: dict) -> str | None:
    """The first step still needing attention, or None when setup is done."""
    for step in STEPS:
        if not step_satisfied(db, state, step):
            return step
    return None


# --- custom target capture (in-memory; mirrors idea_flow's tradeoff) -------

_awaiting_target: set[int] = set()  # chat_ids waiting for a target number


def await_target(chat_id: int) -> None:
    """Arm a capture: the next text message is read as a target percentage."""
    _awaiting_target.add(chat_id)


def awaiting_target(chat_id: int) -> bool:
    return chat_id in _awaiting_target


def target_received(chat_id: int) -> None:
    _awaiting_target.discard(chat_id)


def cancel(chat_id: int) -> None:
    _awaiting_target.discard(chat_id)
