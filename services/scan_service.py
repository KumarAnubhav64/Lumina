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

from sqlalchemy.orm import Session

from logic.scan import ParsedSubject, ParsedTimetable, parse_timetable_json
from models.academic import DayOfWeek, Subject, TimetableSlot
from services.vision import VisionError, call_vision, groq_client, prepare_image

VISION_SYSTEM_PROMPT = """\
You extract weekly college timetables from photos into strict JSON.

STEP-BY-STEP — follow this exact order:

1. IDENTIFY THE GRID: The timetable is a TABLE with rows = days and columns = time slots.
   Read the COLUMN HEADERS across the top row first. Each header is a time range
   like "10:00-11:00 am", "11:00-11:55 am", "12:00-1:30pm", "1:30-2:30 pm", etc.
   Note which columns correspond to which time ranges. Some columns may contain
   "LUNCH" or "BREAK" text (often written vertically) — mark those as non-class columns.

2. READ EACH DAY ROW: For each day (Monday through Friday), scan left to right.
   For each cell in the grid:
   - If the cell is EMPTY or says "LUNCH"/"BREAK"/"TEA" → SKIP it.
   - If the cell contains a course code (like CS-4001, OE-4007) → extract it.
   - If a cell SPANS MULTIPLE COLUMNS (merged cell, typical for labs), the class
     covers the FULL time range of all merged columns. Merge the time ranges.

3. READ THE REFERENCE TABLE: Below the grid there is a table mapping course codes
   to full course names (e.g. CS-4001 → "Cryptography and Network Security").
   Use this to fill in the 'subject' field with the FULL readable name.
   'code' is the short code (e.g. "CS-4001").

4. BUILD THE OUTPUT: For each class found, create one entry:
   {"day": "MONDAY", "subject": "Full Course Name", "code": "CS-4001",
    "start": "10:00", "end": "11:00", "room": "B-305", "lab": false}

RULES:
- 'day' is one of: MONDAY TUESDAY WEDNESDAY THURSDAY FRIDAY SATURDAY SUNDAY.
- Convert ALL times to 24-hour HH:MM. "10:00-11:00 am" → start 10:00, end 11:00.
  "12:00-1:30pm" → start 12:00, end 13:30. "2:30-3:30pm" → start 14:30, end 15:30.
  "5:30-6:30pm" → start 17:30, end 18:30.
- MERGED CELLS: a class spanning two adjacent columns is ONE slot covering the
  FULL combined time range. Example: a merged cell over "2:30-3:30" and "3:30-4:30"
  is one slot 14:30-16:30 — NOT two separate slots.
- SKIP lunch, break, tea, and empty cells entirely — do not include them.
- 'room' = room number if visible (e.g. "B-305", "C-410"); empty string if not visible.
- 'lab' = true if the cell or reference table says "Lab" or "lab".
- Read EVERY class in the grid for EVERY day. Do not skip any day or any class.
- If text is blurry, guess the most reasonable value.

OUTPUT: Only a single JSON object, no markdown, no explanation:
{"slots": [{"day": "MONDAY", "subject": "DBMS", "code": "CS-3001",
 "start": "10:00", "end": "10:55", "room": "B-305", "lab": false}]}
"""

CORRECTIVE_PROMPT = (
    "Your previous answer was not valid JSON. Extract the timetable again and "
    "output ONLY a single JSON object with a 'slots' array. No prose, no "
    "markdown, no top-level array, no trailing commas, no comments."
)


class ScanError(VisionError):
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


def extract_timetable(
    image_bytes: bytes,
    mime: str = "image/jpeg",
    client: object | None = None,
) -> ParsedTimetable:
    """Send an image to the vision model and return a validated timetable.

    If the model's output doesn't parse as JSON, one corrective retry is made
    (models often fix the format when told). `client` is injectable for tests;
    it must expose `client.chat.completions.create(**kwargs)` like the Groq SDK.
    """
    if not image_bytes:
        raise ScanError("Empty image.")
    image_bytes, mime = prepare_image(image_bytes, mime)
    b64 = base64.b64encode(image_bytes).decode("ascii")
    try:
        if client is None:
            client = groq_client()
        text = call_vision(client, b64, mime, VISION_SYSTEM_PROMPT, "Extract the timetable from this photo.")
        if not text:
            raise ScanError("The vision model returned nothing.")
        try:
            return parse_timetable_json(text)
        except ValueError:
            # One corrective retry — the model often repairs the format.
            retry_text = call_vision(
                client, b64, mime, VISION_SYSTEM_PROMPT, CORRECTIVE_PROMPT, corrective=True
            )
            if not retry_text:
                raise ScanError("The vision model returned nothing.")
            try:
                return parse_timetable_json(retry_text)
            except ValueError as exc:
                raise ScanError(
                    f"Couldn't read a valid timetable from that image: {exc} "
                    "Try a clearer, straight-on photo with good lighting."
                ) from exc
    except ScanError:
        raise
    except VisionError as exc:
        raise ScanError(str(exc)) from exc
    except Exception as exc:
        # Rate limits (free tier), network failures, revoked keys — the bot
        # should reply gracefully, not hit the error handler silently.
        raise ScanError(
            f"The vision model call failed: {exc} — check your GROQ_API_KEY "
            "or try again in a minute (free-tier rate limits)."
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
