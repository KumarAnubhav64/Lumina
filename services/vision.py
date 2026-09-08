"""Shared Groq vision plumbing for photo-ingestion features (/scan, calendar).

Image prep (EXIF rotation + downscale so free-tier token budgets survive),
think-block stripping, and the single vision-model call — used by both
`services.scan_service` (timetable from a timetable photo) and
`services.calendar_scan_service` (events from a calendar photo).

Each caller supplies its own system prompt (the extraction contract) and
owns the deterministic parsing of the model's output. This module does no
business logic (design.md §11).
"""

from __future__ import annotations

import io
import re

import groq

from app.config import settings


class VisionError(Exception):
    """Vision pipeline failure with a user-facing message."""


CORRECTIVE_JSON_PROMPT = (
    "Your previous answer was not valid JSON. Extract again and output ONLY "
    "a single JSON object. No prose, no markdown, no top-level array, no "
    "trailing commas, no comments."
)


def groq_client() -> groq.Groq:
    if not settings.GROQ_API_KEY:
        raise VisionError("GROQ_API_KEY is not set — add it to .env to use photo features.")
    return groq.Groq(api_key=settings.GROQ_API_KEY)


_THINK_RE = re.compile(r"<think>.*?(?:</think>|$)", re.DOTALL | re.IGNORECASE)


def strip_think_blocks(text: str) -> str:
    """qwen-family models sometimes emit <think> reasoning blocks — drop them.

    Handles both closed blocks and a dangling unclosed opener (the exact
    pathology seen live: thinking burned the whole budget, so the block
    never closed — the block and any trailing partial reasoning are removed
    entirely).
    """
    return _THINK_RE.sub("", text).strip()


def prepare_image(image_bytes: bytes, mime: str = "image/jpeg") -> tuple[bytes, str]:
    """Downscale + re-encode the photo so the vision call fits the free-tier
    TPM budget (big images starve the answer's token allowance). Falls back
    to the original bytes on any failure.
    """
    try:
        from PIL import Image, ImageOps

        image = Image.open(io.BytesIO(image_bytes))
        # Phone cameras record rotation as an EXIF tag; without applying it
        # the photo can reach the vision model sideways (thumbnail() does
        # not transpose). Real photos are the whole point of these features.
        image = ImageOps.exif_transpose(image)
        image = image.convert("RGB")
        image.thumbnail((2048, 2048), Image.LANCZOS)
        out = io.BytesIO()
        image.save(out, format="JPEG", quality=85)
        return out.getvalue(), "image/jpeg"
    except Exception:
        return image_bytes, mime


def call_vision(
    client: object,
    b64: str,
    mime: str,
    system_prompt: str,
    user_text: str,
    *,
    corrective: bool = False,
    max_tokens: int = 3000,
) -> str:
    """One vision-model call; returns the raw text (which may not be JSON)."""
    messages = [
        {"role": "system", "content": system_prompt},
        {
            "role": "user",
            "content": [
                {"type": "text", "text": user_text},
                {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
            ],
        },
    ]
    kwargs: dict = {
        "model": settings.GROQ_VISION_MODEL,
        "temperature": 0,
        "max_tokens": max_tokens,
        "messages": messages,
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
    return strip_think_blocks(completion.choices[0].message.content or "").strip()
