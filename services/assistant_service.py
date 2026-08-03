"""DB → world-state bridge for the read-only /ask assistant (Slice G).

Gathers the computed facts (attendance snapshots, today's classes, gaps,
right-now status, weekly schedule) using the existing services + pure
logic, renders them via `agents.assistant.render_world_state`, and manages
the conversation-memory table. No business logic lives here.
"""

from __future__ import annotations

from datetime import date, time

from sqlalchemy.orm import Session

from agents.assistant import MAX_HISTORY_MESSAGES, render_world_state
from app.time import today as local_today
from logic.gaps import current_class, current_gap, find_gaps, next_class
from models.academic import DayOfWeek
from models.bot import ConversationMessage
from services.attendance_service import risk_report
from services.timetable_service import (
    TimetableEntry,
    entries_for_date,
    entries_for_weekday,
    entry_for_slot,
    slots_for_entries,
)

KEEP_PER_CHAT = 100  # cap conversation_messages rows per chat


def _render_week(db: Session) -> str:
    lines: list[str] = []
    for day in DayOfWeek:  # enum definition order = MONDAY..SUNDAY
        entries = entries_for_weekday(db, day)
        if not entries:
            lines.append(f"{day.value}: no classes")
        else:
            bits = [
                f"{e.start.strftime('%H:%M')}-{e.end.strftime('%H:%M')} {e.subject}"
                + (f" @ {e.room}" if e.room else "")
                for e in entries
            ]
            lines.append(f"{day.value}: " + " | ".join(bits))
    return "\n".join(lines)


def build_world_state(db: Session, now: time, today: date | None = None) -> str:
    """Render today's computed state — everything the /ask LLM may see.

    `today` is injectable for deterministic tests.
    """
    today = today or local_today()
    entries = entries_for_date(db, today)
    slots = slots_for_entries(entries)
    gaps = find_gaps(slots)
    return render_world_state(
        today=today,
        now=now,
        subjects=risk_report(db),
        entries=entries,
        gaps=gaps,
        in_class=entry_for_slot(entries, current_class(slots, now)),
        current_gap=current_gap(slots, now),
        upcoming=entry_for_slot(entries, next_class(slots, now)),
        week=_render_week(db),
    )


def recent_messages(
    db: Session, chat_id: int, limit: int = MAX_HISTORY_MESSAGES
) -> list[tuple[str, str]]:
    """Most recent conversation turns for a chat, oldest-first."""
    rows = (
        db.query(ConversationMessage)
        .filter(ConversationMessage.chat_id == chat_id)
        .order_by(ConversationMessage.id.desc())
        .limit(limit)
        .all()
    )
    return [(r.role, r.content) for r in reversed(rows)]


def add_message(db: Session, chat_id: int, role: str, content: str) -> None:
    """Persist one conversation turn (memory only — never academic data)."""
    db.add(ConversationMessage(chat_id=chat_id, role=role, content=content))
    # Prune so the memory table doesn't grow unboundedly on Neon free tier.
    db.query(ConversationMessage).filter(
        ConversationMessage.id.in_(
            db.query(ConversationMessage.id)
            .filter_by(chat_id=chat_id)
            .order_by(ConversationMessage.id.desc())
            .offset(KEEP_PER_CHAT)
        )
    ).delete(synchronize_session=False)
    db.commit()
