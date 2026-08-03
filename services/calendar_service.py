"""DB bridge for academic calendar events (holidays, exam days, special days).

Thin layer: CRUD on `CalendarEvent` plus the deterministic \"is this date a
holiday?\" check that the activity plan and status view respect. Ingestion
is by text command or by vision extraction (photo → confirm → apply).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.time import today as local_today
from logic.calendar_scan import (
    KIND_EXAM,
    KIND_HOLIDAY,
    ParsedCalendarEvent,
    classify_kind,
)
from models.calendar import CalendarEvent

VALID_KINDS = (KIND_HOLIDAY, KIND_EXAM, "OTHER")


@dataclass(frozen=True)
class CalendarImportResult:
    added: int
    skipped: int  # duplicates / invalid rows


def _normalize_kind(kind: str) -> str:
    cleaned = (kind or "OTHER").strip().upper()
    if cleaned in ("", "AUTO"):
        return None  # caller resolves from the title
    return cleaned if cleaned in VALID_KINDS else "OTHER"


def add_event(db: Session, event_date: date, title: str, kind: str = "OTHER") -> CalendarEvent:
    """Create an event. Raises ValueError on empty title or a duplicate (date, title).

    kind AUTO (or blank) is guessed from the title via keyword detection.
    """
    cleaned_title = title.strip()
    if not cleaned_title:
        raise ValueError("Event title cannot be empty.")
    cleaned_kind = _normalize_kind(kind)
    if cleaned_kind is None:
        cleaned_kind = classify_kind(cleaned_title)
    dup = (
        db.query(CalendarEvent)
        .filter(
            CalendarEvent.event_date == event_date,
            func.lower(CalendarEvent.title) == cleaned_title.lower(),
        )
        .first()
    )
    if dup is not None:
        raise ValueError(f"'{cleaned_title}' is already on the calendar for {event_date.isoformat()}.")
    event = CalendarEvent(event_date=event_date, title=cleaned_title, kind=cleaned_kind)
    db.add(event)
    db.commit()
    return event


def list_events(
    db: Session, include_past: bool = False, limit: int = 30
) -> list[CalendarEvent]:
    """Events ordered by date; upcoming-only by default."""
    query = db.query(CalendarEvent).order_by(CalendarEvent.event_date)
    if not include_past:
        query = query.filter(CalendarEvent.event_date >= local_today())
    return query.limit(limit).all()


def remove_event(db: Session, event_date: date, title: str | None = None) -> bool:
    """Delete an event on a date (optionally matching a title). Returns False if none."""
    query = db.query(CalendarEvent).filter(CalendarEvent.event_date == event_date)
    if title and title.strip():
        query = query.filter(func.lower(CalendarEvent.title) == title.strip().lower())
    event = query.first()
    if event is None:
        return False
    db.delete(event)
    db.commit()
    return True


def is_holiday(db: Session, day: date) -> bool:
    """A HOLIDAY event on this date makes it a free day in the plan."""
    return (
        db.query(CalendarEvent.id)
        .filter(CalendarEvent.event_date == day, CalendarEvent.kind == KIND_HOLIDAY)
        .first()
        is not None
    )


def upcoming_events(db: Session, days: int = 14) -> list[CalendarEvent]:
    """Events from today through today+days (used by the weekly digest)."""
    today = local_today()
    horizon = today + timedelta(days=days)
    return (
        db.query(CalendarEvent)
        .filter(CalendarEvent.event_date >= today, CalendarEvent.event_date <= horizon)
        .order_by(CalendarEvent.event_date)
        .all()
    )


def apply_parsed_events(db: Session, events: tuple[ParsedCalendarEvent, ...]) -> CalendarImportResult:
    """Write confirmed vision-extracted events; skip duplicates."""
    added = skipped = 0
    for event in events:
        try:
            add_event(db, event.event_date, event.title, event.kind)
            added += 1
        except ValueError:
            skipped += 1
    return CalendarImportResult(added=added, skipped=skipped)
