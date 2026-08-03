"""Deterministic parsing/validation of LLM-extracted calendar events.

Pure functions only — no database access, no I/O, no model imports. The
vision model (Groq) extracts raw JSON from a photo of an academic calendar
(notice board, printed calendar page, screenshot); this module turns that
into validated `ParsedCalendarEvent`s the services layer can write to the
DB after the user confirms.

Rule (design.md §11, §17.4): the model proposes, deterministic code
validates and decides.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from logic.scan import extract_json

KIND_HOLIDAY = "HOLIDAY"
KIND_EXAM = "EXAM"
KIND_OTHER = "OTHER"

_HOLIDAY_WORDS = (
    "holiday", "festival", "festiv", "vacation", "vacat", "day off", "off day",
    "leave", "break", "closure",
)
_EXAM_WORDS = (
    "exam", "test", "quiz", "viva", "assessment", "endsem", "mid-sem", "mid sem",
    "midsem", "midterm", "mid term", "final",
)

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DMY_DATE_RE = re.compile(r"^(\d{1,2})[/-](\d{1,2})[/-](\d{4})$")


@dataclass(frozen=True)
class ParsedCalendarEvent:
    """One event read from the photo (kind is normalized: HOLIDAY/EXAM/OTHER)."""

    event_date: date
    title: str
    kind: str


def _normalize_date(value: object) -> date:
    if not isinstance(value, str):
        raise ValueError("each event needs a 'date' (e.g. 2026-08-15)")
    s = value.strip()
    if _ISO_DATE_RE.match(s):
        try:
            return date.fromisoformat(s)
        except ValueError:
            raise ValueError(f"invalid date {value!r}")
    m = _DMY_DATE_RE.match(s)
    if m:
        day, month, year = (int(g) for g in m.groups())
        try:
            return date(year, month, day)
        except ValueError:
            raise ValueError(f"invalid date {value!r}")
    raise ValueError(f"invalid date {value!r} — use YYYY-MM-DD or DD/MM/YYYY")


def _normalize_title(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("each event needs a 'title'")
    title = value.strip()
    if not title:
        raise ValueError("each event needs a non-empty 'title'")
    return title


def classify_kind(title: str) -> str:
    """Keyword-based kind guess for a human-entered event title (text ingestion).

    Holiday keywords first ("Independence Day holiday"), then exam keywords
    ("Midterm 1"), then a "... Day" suffix heuristic for national/special
    days ("Republic Day", "Sports Day" — usually no classes).
    """
    text = title.strip().lower()
    if not text:
        return KIND_OTHER
    if any(word in text for word in _HOLIDAY_WORDS):
        return KIND_HOLIDAY
    if any(word in text for word in _EXAM_WORDS):
        return KIND_EXAM
    if text.endswith(" day"):
        return KIND_HOLIDAY
    return KIND_OTHER


def _normalize_kind(value: object) -> str:
    if not isinstance(value, str):
        return KIND_OTHER
    return classify_kind(value)


def parse_calendar_json(raw: str) -> tuple[ParsedCalendarEvent, ...]:
    """Parse raw model output into validated calendar events.

    Accepts {\"events\": [...]}, {\"items\": [...]}, {\"slots\": [...]}
    (some models reuse the timetable shape), or a bare array. Duplicates
    (same date + title) are dropped. Raises ValueError with a human-readable
    reason on any structural problem or when nothing valid was found.
    """
    data = extract_json(raw, array_key="events")
    if isinstance(data, dict):
        events_raw = data.get("events")
        if events_raw is None:
            events_raw = data.get("items")
        if events_raw is None:
            events_raw = data.get("slots", [])
    elif isinstance(data, list):
        events_raw = data
    else:
        raise ValueError("expected a JSON object with an 'events' array")
    if not isinstance(events_raw, list):
        raise ValueError("'events' must be an array of entries")
    if not events_raw:
        raise ValueError("no events found in the image")

    events: list[ParsedCalendarEvent] = []
    seen: set[tuple] = set()
    for entry in events_raw:
        if not isinstance(entry, dict):
            raise ValueError("each event must be an object")
        event_date = _normalize_date(entry.get("date"))
        title = _normalize_title(entry.get("title") or entry.get("name"))
        kind_raw = entry.get("kind") or entry.get("type")
        kind = _normalize_kind(kind_raw) if kind_raw is not None else classify_kind(title)
        key = (event_date, title.lower())
        if key in seen:
            continue
        seen.add(key)
        events.append(ParsedCalendarEvent(event_date=event_date, title=title, kind=kind))

    if not events:
        raise ValueError("no valid events found in the image")

    return tuple(sorted(events, key=lambda e: (e.event_date, e.title.lower())))
