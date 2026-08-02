"""DB + vision bridge for timetable ingestion from a photo (Slice F).

The vision model (Groq) extracts a raw JSON timetable from a photo; the
pure logic in `logic.scan` validates it; this module matches it against
existing subjects and writes it to the DB.

Rule (design.md §11): the model proposes, deterministic code writes.
"""

from __future__ import annotations

import base64
import re
from dataclasses import dataclass

import groq
from sqlalchemy.orm import Session

from app.config import settings
from logic.scan import ParsedSubject, ParsedTimetable, parse_timetable_json
from models.academic import DayOfWeek, Subject, TimetableSlot

VISION_SYSTEM_PROMPT = (
    "You extract weekly college timetables from photos into strict JSON. Rules:\n"
    "- Read every class you can see. If text is blurry, guess the most reasonable value.\n"
    "- 'day' is one of: MONDAY TUESDAY WEDNESDAY THURSDAY FRIDAY SATURDAY SUNDAY.\n"
    "- 'start' and 'end' are 24-hour times like '09:00' or '9:00'. end must be after start.\n"
    "- 'subject' is the short subject name; 'code' is the course code if visible (optional).\n"
    "- 'room' is the room number if visible (optional).\n"
    "- 'lab' is true for labs/practical sessions, otherwise false.\n"
    "- Only output a single JSON object, no markdown, no explanation:\n"
    '{"slots": [{"day": "MONDAY", "subject": "DBMS", "code": "DBMS301", '
    '"start": "09:00", "end": "10:00", "room": "R-101", "lab": false}]}'
)


class ScanError(Exception):
    """User-facing failure extracting/parsing a timetable photo."""


@dataclass(frozen=True)
class ScanPreview:
    """What applying a parsed timetable would do (shown before confirmation)."""

    existing_slots: int
    new_subjects: tuple[str, ...]
    slot_count: int


@dataclass(frozen=True)
class ScanResult:
    subjects_created: int
    slots_written: int


def _groq_client() -> groq.Groq:
    if not settings.GROQ_API_KEY:
        raise ScanError("GROQ_API_KEY is not set — add it to .env to scan a timetable photo.")
    return groq.Groq(api_key=settings.GROQ_API_KEY)


def extract_timetable(
    image_bytes: bytes,
    mime: str = "image/jpeg",
    client: object | None = None,
) -> ParsedTimetable:
    """Send an image to the vision model and return a validated timetable.

    `client` is injectable for tests; it must expose
    `client.chat.completions.create(**kwargs)` like the Groq SDK.
    """
    if not image_bytes:
        raise ScanError("Empty image.")
    if client is None:
        client = _groq_client()
    b64 = base64.b64encode(image_bytes).decode("ascii")
    try:
        completion = client.chat.completions.create(
            model=settings.GROQ_VISION_MODEL,
            temperature=0,
            max_tokens=2000,
            messages=[
                {"role": "system", "content": VISION_SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "Extract the timetable from this photo."},
                        {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
                    ],
                },
            ],
        )
    except Exception as exc:
        # Rate limits (free tier), network failures, revoked keys — the bot
        # should reply gracefully, not hit the error handler silently.
        raise ScanError(
            f"The vision model call failed: {exc} — check your GROQ_API_KEY and try again."
        ) from exc
    text = (completion.choices[0].message.content or "").strip()
    if not text:
        raise ScanError("The vision model returned nothing.")
    try:
        return parse_timetable_json(text)
    except ValueError as exc:
        raise ScanError(
            f"Couldn't read a valid timetable from that image: {exc} "
            "Try a clearer, straight-on photo with good lighting."
        ) from exc


def match_subjects(db: Session, parsed: ParsedTimetable) -> ScanPreview:
    """Which parsed subjects already exist vs. would be created, plus slot counts."""
    existing_codes = {s.code.upper() for s in db.query(Subject).all() if s.code}
    existing_names = {s.name.strip().lower() for s in db.query(Subject).all()}
    new_subjects: set[str] = set()
    for subject in parsed.subjects:
        code_matches = subject.code and subject.code.upper() in existing_codes
        name_matches = subject.name.strip().lower() in existing_names
        if not code_matches and not name_matches:
            new_subjects.add(subject.name)
    return ScanPreview(
        existing_slots=db.query(TimetableSlot).count(),
        new_subjects=tuple(sorted(new_subjects)),
        slot_count=parsed.weekly_slot_count(),
    )


def _derive_code_base(name: str) -> str:
    letters = re.sub(r"[^A-Za-z0-9]", "", name)
    return (letters.upper()[:6]) or "SUBJ"


def _unique_code(db: Session, name: str) -> str:
    existing = {s.code.upper() for s in db.query(Subject).all() if s.code}
    base = _derive_code_base(name)
    candidate, i = base, 1
    while candidate.upper() in existing:
        candidate = f"{base}{i}"
        i += 1
    return candidate


def apply_timetable(db: Session, parsed: ParsedTimetable) -> ScanResult:
    """Create missing subjects and replace the whole weekly timetable.

    Attendance history is preserved: subjects are matched by code/name, so
    existing subjects keep their logs. Only timetable_slots are replaced —
    a scanned photo is the authoritative weekly schedule.
    """
    by_code: dict[str, Subject] = {
        s.code.upper(): s for s in db.query(Subject).all() if s.code
    }
    by_name: dict[str, Subject] = {
        s.name.strip().lower(): s for s in db.query(Subject).all()
    }

    subjects_created = 0
    for subject in parsed.subjects:
        if subject.code and subject.code.upper() in by_code:
            continue
        if subject.name.strip().lower() in by_name:
            continue
        new = Subject(
            name=subject.name,
            code=subject.code or _unique_code(db, subject.name),
            professor_name=None,
            target_attendance_percentage=75.0,
        )
        db.add(new)
        db.flush()
        by_code[new.code.upper()] = new
        by_name[new.name.strip().lower()] = new
        subjects_created += 1

    db.query(TimetableSlot).delete()

    slots_written = 0
    for slot in parsed.slots:
        subject: Subject | None = None
        if slot.code:
            subject = by_code.get(slot.code.upper())
        if subject is None:
            subject = by_name.get(slot.subject.strip().lower())
        if subject is None:
            continue  # defensive — subjects are derived from slots
        db.add(
            TimetableSlot(
                subject_id=subject.id,
                day_of_week=DayOfWeek[slot.day],
                start_time=slot.start,
                end_time=slot.end,
                room_number=slot.room,
                is_lab=slot.is_lab,
            )
        )
        slots_written += 1

    db.commit()
    return ScanResult(subjects_created=subjects_created, slots_written=slots_written)
