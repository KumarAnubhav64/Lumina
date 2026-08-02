"""In-memory state for the /scan (timetable from photo) flow.

Short-lived confirmation state keyed by chat id: after extraction the user
must explicitly Apply / Retry / Cancel. State is lost on restart, which is
fine — a stale pending scan simply expires.
"""

from __future__ import annotations

from dataclasses import dataclass

from logic.scan import ParsedTimetable
from services.scan_service import ScanPreview


@dataclass
class PendingScan:
    parsed: ParsedTimetable
    preview: ScanPreview


_awaiting_photo: set[int] = set()
_pending: dict[int, PendingScan] = {}


def begin(chat_id: int) -> None:
    """Start a scan: the next photo this chat sends is treated as a timetable."""
    _awaiting_photo.add(chat_id)
    _pending.pop(chat_id, None)


def awaiting_photo(chat_id: int) -> bool:
    return chat_id in _awaiting_photo


def photo_received(chat_id: int) -> None:
    _awaiting_photo.discard(chat_id)


def store(chat_id: int, parsed: ParsedTimetable, preview: ScanPreview) -> None:
    _pending[chat_id] = PendingScan(parsed=parsed, preview=preview)


def take(chat_id: int) -> PendingScan | None:
    return _pending.pop(chat_id, None)


def retry(chat_id: int) -> None:
    _pending.pop(chat_id, None)
    _awaiting_photo.add(chat_id)


def cancel(chat_id: int) -> None:
    _pending.pop(chat_id, None)
    _awaiting_photo.discard(chat_id)
