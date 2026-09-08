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

FOLLOW THESE STEPS IN ORDER — DO NOT SKIP ANY STEP:

=== STEP 1: BUILD THE CODE→NAME LOOKUP TABLE ===
Below the timetable grid there is a REFERENCE TABLE with columns like
"Sl. No.", "Course Code", "Credits", "Course Name", etc.
Read EVERY row of this reference table and build a mapping:
  CS-4001 → "Cryptography and Network Security"
  OE-4007 → "Open Elective II (Optimization Technique)"
  ...etc for EVERY code listed.
This mapping is AUTHORITATIVE. You MUST use these exact names.
NEVER invent or guess a course name. NEVER use a name from the grid cells.

=== STEP 2: IDENTIFY THE GRID STRUCTURE ===
The timetable is a grid/table. Read the COLUMN HEADERS across the top.
Each header is a time range (e.g. "10:00-11:00 am", "11:00-11:55 am",
"12:00-12:55 pm", "1:00-2:30 pm", "2:30-3:30 pm", etc).
Note which columns have "LUNCH" or "BREAK" text (often written vertically
in a narrow column) — mark those as non-class columns and skip them.

=== STEP 3: SCAN EVERY CELL — ROW BY ROW, LEFT TO RIGHT ===
For EACH day (Monday through Friday), scan EVERY cell in that row:
- EMPTY cell → SKIP.
- "LUNCH" / "BREAK" / "TEA" cell → SKIP.
- Cell with a course code (e.g. "CS-4001", "OE-4007") → EXTRACT it.
- Cell text like "CS-4103 lab 1" → EXTRACT it, mark as lab.
- Cell that SPANS MULTIPLE COLUMNS (merged cell) → the class covers
  the FULL combined time of all merged columns. ONE slot, not two.

CRITICAL: Some rows contain classes the model often misses:
- A "Lab" row may appear BELOW the main class rows for a day.
  It often contains text like "CS-4103 lab 1" or "Lab" with a course code.
  This IS a real class — extract it with "lab": true.
- Do NOT skip any row that contains a course code, even if it looks
  different from other rows.

=== STEP 4: LOOK UP EACH CODE IN THE TABLE FROM STEP 1 ===
For every code you extracted (e.g. OE-4009), look it up in the
reference table mapping. Use the EXACT name from the table.
  Example: OE-4009 → "Research Methodology" (from the reference table).
  NOT "Open Elective III" — that is OE-4027, not OE-4009.

=== STEP 5: BUILD THE OUTPUT ===
For each class, output one entry:
{"day": "MONDAY", "subject": "EXACT NAME FROM TABLE", "code": "CS-4001",
 "start": "10:00", "end": "11:00", "room": "B-305", "lab": false}

RULES:
- 'day' is one of: MONDAY TUESDAY WEDNESDAY THURSDAY FRIDAY SATURDAY SUNDAY.
- Convert ALL times to 24-hour HH:MM.
  "10:00-11:00 am" → 10:00–11:00
  "11:00-11:55 am" → 11:00–11:55
  "12:00-12:55 pm" → 12:00–12:55
  "1:00-2:30 pm" → 13:00–14:30
  "2:30-3:30 pm" → 14:30–15:30
  "3:30-4:30 pm" → 15:30–16:30
  "4:30-5:30 pm" → 16:30–17:30
  "5:30-6:30 pm" → 17:30–18:30
- MERGED CELLS: one class across two columns = ONE slot with combined time.
- SKIP lunch/break/empty cells.
- 'room' = room if visible (e.g. "B-305"); empty string if not.
- 'lab' = true if cell text contains "lab" or reference table says "Lab".
- Read EVERY class for EVERY day. Do not skip any.

OUTPUT — single JSON object only, no markdown, no explanation:
{"slots": [{"day": "MONDAY", "subject": "Cryptography and Network Security",
 "code": "CS-4001", "start": "10:00", "end": "11:00", "room": "B-305", "lab": false}]}
"""

CORRECTIVE_PROMPT = (
    "Your previous answer was not valid JSON. Extract the timetable again and "
    "output ONLY a single JSON object with a 'slots' array. No prose, no "
    "markdown, no top-level array, no trailing commas, no comments."
)

VERIFY_PROMPT = """\
You previously extracted this timetable. Here is your extraction:

{extracted_json}

Now VERIFY it against the image. Check EVERY cell in the grid carefully:

1. MISSING CLASSES: Are there any classes in the grid that are NOT in the
   extraction? Pay special attention to:
   - "Lab" rows (often below main classes, e.g. "CS-4103 lab 1")
   - Merged cells spanning multiple columns
   - Classes in less-obvious positions

2. WRONG CODE→NAME: For each entry, verify the subject name matches the
   course code using the REFERENCE TABLE at the bottom of the image.
   Common mistakes:
   - OE-4009 is "Research Methodology" NOT "Open Elective III"
   - OE-4031 is "Computer Vision" NOT "Satellite Communication"
   - OE-4001 is "Satellite Communication" NOT "Computer Vision"
   - CS-4103 is "Cryptography and Network Security Lab 1"

3. WRONG TIMES: Verify each start/end time matches the column header.

4. DUPLICATE OR HALLUCINATED: Remove any entry not actually in the grid.

Output the CORRECTED JSON. If no changes needed, output the original.
Single JSON object only, no markdown, no explanation:
"""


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

    Two-pass approach: first pass extracts, second pass verifies against the
    image and corrects errors (missing labs, wrong code→name mappings, wrong
    times). `client` is injectable for tests.
    """
    if not image_bytes:
        raise ScanError("Empty image.")
    image_bytes, mime = prepare_image(image_bytes, mime)
    b64 = base64.b64encode(image_bytes).decode("ascii")
    try:
        if client is None:
            client = groq_client()

        # --- Pass 1: extract ---
        text = call_vision(client, b64, mime, VISION_SYSTEM_PROMPT, "Extract the timetable from this photo.")
        if not text:
            raise ScanError("The vision model returned nothing.")
        try:
            parsed = parse_timetable_json(text)
        except ValueError:
            # One corrective retry for JSON format.
            retry_text = call_vision(
                client, b64, mime, VISION_SYSTEM_PROMPT, CORRECTIVE_PROMPT, corrective=True
            )
            if not retry_text:
                raise ScanError("The vision model returned nothing.")
            try:
                parsed = parse_timetable_json(retry_text)
            except ValueError as exc:
                raise ScanError(
                    f"Couldn't read a valid timetable from that image: {exc} "
                    "Try a clearer, straight-on photo with good lighting."
                ) from exc

        # --- Pass 2: verify & correct ---
        import json as _json
        extracted_json = _json.dumps(
            {"slots": [
                {"day": s.day, "subject": s.subject, "code": s.code,
                 "start": s.start.strftime("%H:%M"), "end": s.end.strftime("%H:%M"),
                 "room": s.room or "", "lab": s.is_lab}
                for s in parsed.slots
            ]},
            indent=2,
        )
        verify_text = call_vision(
            client, b64, mime, VISION_SYSTEM_PROMPT,
            VERIFY_PROMPT.format(extracted_json=extracted_json),
        )
        if verify_text:
            try:
                verified = parse_timetable_json(verify_text)
                # Keep the verification result only if it found MORE classes
                # (the verify pass should never reduce coverage).
                if len(verified.slots) >= len(parsed.slots):
                    parsed = verified
            except ValueError:
                pass  # verification returned bad JSON — keep first pass

        return parsed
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
