"""DB bridge for per-gap plans (Slice M — the 'one rule').

Thin layer: stores the plan the user states for one free gap, reads it
back for the mid-gap reminder, and flags it as reminded. No business rules
beyond validation/upsert — the trigger timing lives in bot/triggers.py.
"""

from __future__ import annotations

from datetime import date, time

from sqlalchemy.orm import Session

from models.bot import GapPlan


def store_plan(
    db: Session,
    chat_id: int,
    day: date,
    gap_start: time,
    gap_end: time,
    plan_text: str,
) -> GapPlan:
    """Upsert the plan for (chat_id, day, gap_start) and drop stale ones.

    Plans only matter for the day they were made — a gap plan for yesterday
    can never fire a reminder, so cleaning it out keeps the table tiny
    (single user, a few rows per day).
    """
    text = plan_text.strip()
    if not text:
        raise ValueError("A plan can't be empty.")
    db.query(GapPlan).filter(GapPlan.chat_id == chat_id, GapPlan.day < day).delete()
    existing = (
        db.query(GapPlan)
        .filter_by(chat_id=chat_id, day=day, gap_start=gap_start)
        .first()
    )
    if existing is None:
        plan = GapPlan(
            chat_id=chat_id,
            day=day,
            gap_start=gap_start,
            gap_end=gap_end,
            plan_text=text,
        )
        db.add(plan)
    else:
        existing.plan_text = text
        existing.gap_end = gap_end
        plan = existing
    db.commit()
    return plan


def get_plan(db: Session, chat_id: int, day: date, gap_start: time) -> GapPlan | None:
    """The plan for one gap, if the user made one."""
    return (
        db.query(GapPlan)
        .filter_by(chat_id=chat_id, day=day, gap_start=gap_start)
        .first()
    )


def mark_reminded(db: Session, plan: GapPlan) -> None:
    """Flag the plan as reminded so the reminder fires exactly once."""
    plan.reminded = True
    db.commit()
