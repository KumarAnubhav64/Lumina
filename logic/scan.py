"""Deterministic parsing/validation of LLM-extracted timetables.

Pure functions only — no database access, no I/O, no model imports. The
vision model (Groq) extracts raw JSON from a photo of a timetable; this
module turns that into a validated `ParsedTimetable` that the services
layer can write to the DB.

Rule (design.md §11, §17.4): the model proposes, deterministic code
validates and decides.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import time

DAY_NAMES = (
    "MONDAY",
    "TUESDAY",
    "WEDNESDAY",
    "THURSDAY",
    "FRIDAY",
    "SATURDAY",
    "SUNDAY",
)

# Full, 3-letter, and 2-letter spellings — lowercased keys, so lookups
# can simply use `value.strip().lower()`.
_DAY_ALIASES: dict[str, str] = {}
for _name in DAY_NAMES:
    _lower = _name.lower()
    _DAY_ALIASES[_lower] = _name
    _DAY_ALIASES[_lower[:3]] = _name
    _DAY_ALIASES[_lower[:2]] = _name

_WEEK_ORDER = {name: i for i, name in enumerate(DAY_NAMES)}


@dataclass(frozen=True)
class ParsedSubject:
    code: str | None
    name: str


@dataclass(frozen=True)
class ParsedSlot:
    """One class read from the photo (day is a normalized DAY_NAMES string)."""

    day: str
    subject: str
    code: str | None
    start: time
    end: time
    room: str | None
    is_lab: bool


@dataclass(frozen=True)
class ParsedTimetable:
    subjects: tuple[ParsedSubject, ...]  # derived from slots, sorted by name
    slots: tuple[ParsedSlot, ...]  # sorted by day then start

    def weekly_slot_count(self) -> int:
        return len(self.slots)


def extract_json(raw: str, array_key: str = "slots") -> object:
    """Pull JSON out of model output — tolerates ``` fences, prose around the
    JSON, and (as a fallback) a bare array, wrapped as {array_key: ...}
    (defaults to "slots" for timetables; calendar parsing passes "events")."""
    if not isinstance(raw, str):
        raise ValueError("model did not return text")
    text = raw.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```$", "", text)

    # 1) A JSON object (the instructed shape). If the text starts with '[',
    # it's a bare array — skip object extraction so a single-element array's
    # inner object isn't captured (the array fallback below wraps it).
    if not text.startswith("["):
        start, end = text.find("{"), text.rfind("}")
        if start != -1 and end > start:
            try:
                data = json.loads(text[start : end + 1])
                if isinstance(data, dict):
                    return data
            except json.JSONDecodeError:
                pass

    # 2) Fallback: a bare array — the model forgot the wrapper.
    start, end = text.find("["), text.rfind("]")
    if start != -1 and end > start:
        try:
            data = json.loads(text[start : end + 1])
            if isinstance(data, list):
                return {array_key: data}
        except json.JSONDecodeError:
            pass

    raise ValueError("no JSON object found in model output")


def _normalize_day(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("each slot needs a 'day' (e.g. MONDAY)")
    normalized = _DAY_ALIASES.get(value.strip().lower())
    if normalized is None:
        raise ValueError(f"unknown day {value!r} — use e.g. MONDAY")
    return normalized


def _normalize_time(value: object, field_name: str) -> time:
    if not isinstance(value, str):
        raise ValueError(f"slot '{field_name}' must be a time string like '09:00'")
    s = value.strip().lower().replace(" ", "").replace(".", "")
    if not s:
        raise ValueError(f"slot '{field_name}' is empty")
    meridian: str | None = None
    if s.endswith("am") or s.endswith("pm"):
        meridian = s[-2:]
        s = s[:-2]
    if ":" in s:
        parts = s.split(":")
        if len(parts) != 2:
            raise ValueError(f"invalid time {value!r}")
        hour_s, minute_s = parts
    else:
        hour_s, minute_s = s, "0"
    if not hour_s.isdigit() or not minute_s.isdigit():
        raise ValueError(f"invalid time {value!r}")
    hour, minute = int(hour_s), int(minute_s)
    if meridian:
        if not 1 <= hour <= 12:
            raise ValueError(f"invalid 12-hour time {value!r}")
        if meridian == "pm" and hour != 12:
            hour += 12
        elif meridian == "am" and hour == 12:
            hour = 0
    elif not 0 <= hour <= 23:
        raise ValueError(f"invalid 24-hour time {value!r}")
    if not 0 <= minute <= 59:
        raise ValueError(f"invalid time {value!r}")
    return time(hour, minute)


def _parse_bool(value: object) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        return value.strip().lower() in ("true", "yes", "1", "y")
    return False


def _clean_optional(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


# Codes occasionally come back with the cell's lab label glued on
# ('CS-3101 Lab1', 'CS-3105 Labl') — strip it so subject identity (and
# matching against stored subjects in apply_timetable) stays stable
# across scans of the same timetable. The separator is required so a
# legitimate code like 'CS3101LAB' is never mangled.
_LAB_ORDINAL_RE = re.compile(r"\s+(?:lab\s*\d*|labl)\s*$", re.IGNORECASE)


def _normalize_code(value: object) -> str | None:
    code = _clean_optional(value)
    if code is None:
        return None
    return _LAB_ORDINAL_RE.sub("", code).strip() or None


def parse_timetable_json(raw: str) -> ParsedTimetable:
    """Parse raw model output into a validated ParsedTimetable.

    Raises ValueError with a human-readable reason on any structural
    problem (missing day, bad time, end <= start, no classes, non-JSON).
    Identical duplicate slots are dropped.
    """
    data = extract_json(raw)
    if not isinstance(data, dict):
        raise ValueError("expected a JSON object with a 'slots' array")
    slots_raw = data.get("slots")
    if slots_raw is None:
        slots_raw = data.get("entries", [])
    if not isinstance(slots_raw, list):
        raise ValueError("'slots' must be an array of entries")
    if not slots_raw:
        raise ValueError("no classes found in the image")

    subjects: dict[str, ParsedSubject] = {}
    slots: list[ParsedSlot] = []
    seen: set[tuple] = set()
    for entry in slots_raw:
        if not isinstance(entry, dict):
            raise ValueError("each slot must be an object")
        day = _normalize_day(entry.get("day"))
        subject_name = _clean_optional(entry.get("subject"))
        if subject_name is None:
            raise ValueError("each slot needs a 'subject' name")
        code_raw = _clean_optional(entry.get("code"))
        code = _normalize_code(entry.get("code"))
        start = _normalize_time(entry.get("start"), "start")
        end = _normalize_time(entry.get("end"), "end")
        if end <= start and start >= time(12, 0) and end < time(12, 0):
            # Bare 12-hour PM time without a meridian (common in scanned
            # timetables, e.g. end "1:30" for a "12:00" start) — assume PM.
            end = time(end.hour + 12, end.minute)
        if end <= start:
            raise ValueError(f"slot {subject_name} has end {end} before start {start}")
        # If the code itself says "lab" ("CS-3101 Lab1"), treat the slot as a
        # lab even when the model forgot the lab flag.
        is_lab = _parse_bool(entry.get("lab")) or bool(
            code_raw and "lab" in code_raw.lower()
        )
        slot = ParsedSlot(
            day=day,
            subject=subject_name,
            code=code,
            start=start,
            end=end,
            room=_clean_optional(entry.get("room")),
            is_lab=is_lab,
        )
        subject_key = (code or "").upper() or subject_name.lower()
        dedupe_key = (day, start, end, subject_key)
        if dedupe_key in seen:
            continue
        seen.add(dedupe_key)
        slots.append(slot)
        if subject_key not in subjects:
            subjects[subject_key] = ParsedSubject(code=code, name=subject_name)

    if not slots:
        raise ValueError("no valid classes found in the image")

    ordered_slots = tuple(sorted(slots, key=lambda s: (_WEEK_ORDER[s.day], s.start, s.end)))
    ordered_subjects = tuple(sorted(subjects.values(), key=lambda s: s.name.lower()))
    return ParsedTimetable(subjects=ordered_subjects, slots=ordered_slots)
