"""Vision bridge for academic calendar ingestion from a photo.

Same pattern as `services.scan_service`: the vision model (Groq) extracts
raw JSON from a photo of a calendar page / notice board; the pure logic in
`logic.calendar_scan` validates it; the service confirms with the user
before writing anything to the DB.

Rule (design.md §11): the model proposes, deterministic code writes.
"""

from __future__ import annotations

import base64

from logic.calendar_scan import ParsedCalendarEvent, parse_calendar_json
from services.vision import (
    CORRECTIVE_JSON_PROMPT,
    VisionError,
    call_vision,
    groq_client,
    prepare_image,
)

CALENDAR_VISION_PROMPT = (
    "You extract academic calendar events from photos (printed calendars, "
    "notice boards, screenshots) into strict JSON. Rules:\\n"
    "- Every dated item (holiday, festival, exam, vacation, special day, "
    "assignment deadline) is one event.\\n"
    "- 'date': the event's date as YYYY-MM-DD or DD/MM/YYYY. If only a range "
    "or month is visible, use the first date given; skip undated items.\\n"
    "- 'title': the short readable name of the event (e.g. 'Independence "
    "Day', 'Midterm 1', 'Sports Day').\\n"
    "- 'kind': 'HOLIDAY' for holidays/festivals/vacations/day-offs, 'EXAM' "
    "for exams/tests/vivas/assessments, 'OTHER' otherwise.\\n"
    "- Read every legible item; if text is blurry, guess the most reasonable "
    "value; skip pure decorations like page titles or headers.\\n"
    "- Only output a single JSON object, no markdown, no explanation:\\n"
    '{"events": [{"date": "2026-08-15", "title": "Independence Day", "kind": "HOLIDAY"}]}'
)


class CalendarScanError(VisionError):
    """User-facing failure extracting/parsing a calendar photo."""


def extract_calendar(
    image_bytes: bytes,
    mime: str = "image/jpeg",
    client: object | None = None,
) -> tuple[ParsedCalendarEvent, ...]:
    """Send an image to the vision model and return validated calendar events.

    One corrective retry is made if the output doesn't parse. `client` is
    injectable for tests (same shape as the Groq SDK).
    """
    if not image_bytes:
        raise CalendarScanError("Empty image.")
    image_bytes, mime = prepare_image(image_bytes, mime)
    b64 = base64.b64encode(image_bytes).decode("ascii")
    try:
        if client is None:
            client = groq_client()
        text = call_vision(
            client, b64, mime, CALENDAR_VISION_PROMPT, "Extract the calendar events from this photo."
        )
        if not text:
            raise CalendarScanError("The vision model returned nothing.")
        try:
            return parse_calendar_json(text)
        except ValueError:
            # One corrective retry — the model often repairs the format.
            retry_text = call_vision(
                client,
                b64,
                mime,
                CALENDAR_VISION_PROMPT,
                CORRECTIVE_JSON_PROMPT,
                corrective=True,
            )
            if not retry_text:
                raise CalendarScanError("The vision model returned nothing.")
            try:
                return parse_calendar_json(retry_text)
            except ValueError as exc:
                raise CalendarScanError(
                    f"Couldn't read a valid calendar from that image: {exc} "
                    "Try a clearer, straight-on photo with good lighting."
                ) from exc
    except CalendarScanError:
        raise
    except VisionError as exc:
        raise CalendarScanError(str(exc)) from exc
    except Exception as exc:
        # Rate limits (free tier), network failures, revoked keys.
        raise CalendarScanError(
            f"The vision model call failed: {exc} — check your GROQ_API_KEY "
            "or try again in a minute (free-tier rate limits)."
        ) from exc
