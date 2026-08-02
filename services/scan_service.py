"""DB + vision bridge for timetable ingestion from a photo (Slice F).

The vision model (Groq) extracts a raw JSON timetable from a photo; the
pure logic in `logic.scan` validates it; this module matches it against
existing subjects and writes it to the DB.

Rule (design.md §11): the model proposes, deterministic code writes.
"""

from __future__ import annotations

import base64
import io
import re
from dataclasses import dataclass

import groq
from sqlalchemy.orm import Session

from app.config import settings
from logic.scan import ParsedSubject, ParsedTimetable, parse_timetable_json
from models.academic import DayOfWeek, Subject, TimetableSlot

VISION_SYSTEM_PROMPT = (
    "You extract weekly college timetables from photos into strict JSON. "
    "The photo is a timetable grid: rows are days, columns are time slots, "
    "and a course reference table below maps codes to names. Rules:\n"
    "- 'day' is one of: MONDAY TUESDAY WEDNESDAY THURSDAY FRIDAY SATURDAY SUNDAY.\n"
    "- Convert EVERY time to 24-hour 'HH:MM'. Header cells like '9:00-9:55 am', "
    "'12:00-1:30pm', '1:30-2:30 pm' become 09:00-09:55, 12:00-13:30, 13:30-14:30. "
    "Afternoon times are PM.\n"
    "- MERGED CELLS are common: a single class drawn across TWO adjacent time "
    "columns (typical for labs) is ONE slot covering the WHOLE span. Its text is "
    "centered over both columns — do not assign it to just one column. Example: a "
    "merged lab over '2:30-3:25' and '3:30-4:25' is one slot 14:30-16:25, never "
    "14:30-15:25 and never two slots.\n"
    "- Skip empty cells, 'LUNCH'/'BREAK'/'TEA' cells, and anything that is not a class.\n"
    "- 'subject': prefer the readable course name from the reference table "
    "(e.g. 'DBMS' for code CS-3001); 'code': the course code (e.g. 'CS-3001').\n"
    "- 'room' only if a room number is visible; 'lab' true for lab/practical "
    "sessions (name contains 'Lab' or code like CS-3101).\n"
    "- Read every class in the grid. If text is blurry, guess the most reasonable value.\n"
    "- Only output a single JSON object, no markdown, no explanation, no array at top level:\n"
    '{"slots": [{"day": "MONDAY", "subject": "DBMS", "code": "CS-3001", '
    '"start": "10:00", "end": "10:55", "room": "", "lab": false}]}'
)

CORRECTIVE_PROMPT = (
    "Your previous answer was not valid JSON. Extract the timetable again and "
    "output ONLY a single JSON object with a 'slots' array. No prose, no "
    "markdown, no top-level array, no trailing commas, no comments."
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


_THINK_RE = re.compile(r"<think>.*?(?:</think>|$)", re.DOTALL | re.IGNORECASE)


def _strip_think_blocks(text: str) -> str:
    """qwen-family models sometimes emit <think> reasoning blocks — drop them.

    Handles both closed blocks and a dangling unclosed opener (the exact
    pathology seen live: thinking burned the whole budget, so the block
    never closed — the block and any trailing partial reasoning are removed
    entirely).
    """
    return _THINK_RE.sub("", text).strip()


def _prepare_image(image_bytes: bytes, mime: str = "image/jpeg") -> tuple[bytes, str]:
    """Downscale + re-encode the photo so the vision call fits the free-tier
    TPM budget (big images starve the answer's token allowance). Falls back
    to the original bytes on any failure.
    """
    try:
        from PIL import Image, ImageOps

        image = Image.open(io.BytesIO(image_bytes))
        # Phone cameras record rotation as an EXIF tag; without applying it
        # the timetable can reach the vision model sideways (thumbnail() does
        # not transpose). Real photos are the whole point of /scan.
        image = ImageOps.exif_transpose(image)
        image = image.convert("RGB")
        image.thumbnail((1024, 1024), Image.LANCZOS)
        out = io.BytesIO()
        image.save(out, format="JPEG", quality=85)
        return out.getvalue(), "image/jpeg"
    except Exception:
        return image_bytes, mime


def _call_vision(
    client: object, b64: str, mime: str, corrective: bool = False
) -> str:
    """One vision-model call; returns the raw text (which may not be JSON)."""
    user_text = (
        CORRECTIVE_PROMPT if corrective else "Extract the timetable from this photo."
    )
    kwargs: dict = {
        "model": settings.GROQ_VISION_MODEL,
        "temperature": 0,
        "max_tokens": 3000,
        "messages": [
            {"role": "system", "content": VISION_SYSTEM_PROMPT},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": user_text},
                    {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
                ],
            },
        ],
    }
    # qwen3.6-27b thinks by default and can burn the whole token budget before
    # emitting JSON — turn reasoning off for direct structured output. Some
    # models reject the kwarg; degrade gracefully to a plain call (think-block
    # stripping + the corrective retry still cover the output).
    try:
        kwargs["reasoning_effort"] = "none"
        completion = client.chat.completions.create(**kwargs)
    except (groq.BadRequestError, TypeError):
        kwargs.pop("reasoning_effort", None)
        completion = client.chat.completions.create(**kwargs)
    return _strip_think_blocks(completion.choices[0].message.content or "").strip()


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
    if client is None:
        client = _groq_client()
    image_bytes, mime = _prepare_image(image_bytes, mime)
    b64 = base64.b64encode(image_bytes).decode("ascii")
    try:
        text = _call_vision(client, b64, mime)
        if not text:
            raise ScanError("The vision model returned nothing.")
        try:
            return parse_timetable_json(text)
        except ValueError:
            # One corrective retry — the model often repairs the format.
            retry_text = _call_vision(client, b64, mime, corrective=True)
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
