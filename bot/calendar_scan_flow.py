"""In-memory state for the /calendar scan (calendar from photo) flow.

Mirrors `bot.scan_flow`: after extraction the user must explicitly
Apply / Retry / Cancel before anything is written. State is lost on
restart, which is fine — a stale pending import simply expires.
"""

from __future__ import annotations

from dataclasses import dataclass

from logic.calendar_scan import ParsedCalendarEvent


@dataclass
class PendingCalendar:
    events: tuple[ParsedCalendarEvent, ...]


_awaiting_photo: set[int] = set()
_pending: dict[int, PendingCalendar] = {}


def begin(chat_id: int) -> None:
    """Start a calendar scan: the next photo this chat sends is treated as a calendar."""
    _awaiting_photo.add(chat_id)
    _pending.pop(chat_id, None)


def awaiting_photo(chat_id: int) -> bool:
    return chat_id in _awaiting_photo


def photo_received(chat_id: int) -> None:
    _awaiting_photo.discard(chat_id)


def store(chat_id: int, events: tuple[ParsedCalendarEvent, ...]) -> None:
    _pending[chat_id] = PendingCalendar(events=events)


def take(chat_id: int) -> PendingCalendar | None:
    return _pending.pop(chat_id, None)


def retry(chat_id: int) -> None:
    _pending.pop(chat_id, None)
    _awaiting_photo.add(chat_id)


def cancel(chat_id: int) -> None:
    _pending.pop(chat_id, None)
    _awaiting_photo.discard(chat_id)
