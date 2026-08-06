"""In-memory state for the per-gap plan ask (Slice M — the 'one rule').

When a gap starts, the trigger loop sends the ask and arms this flow: the
next *text* message from that chat is the user's own plan for that gap
(never a suggestion, never auto-captured). Text is otherwise ignored —
this flow is the only thing that consumes a reply.

State is lost on restart, which is fine — the gap just doesn't get a
reminder (nothing was written).
"""

from __future__ import annotations

from datetime import date, time

_pending: dict[int, tuple[date, time, time]] = {}  # chat_id -> (day, start, end)


def begin(chat_id: int, day: date, gap_start: time, gap_end: time) -> None:
    """Arm a plan capture: the next text message becomes this gap's plan."""
    _pending[chat_id] = (day, gap_start, gap_end)


def awaiting(chat_id: int) -> bool:
    return chat_id in _pending


def take(chat_id: int) -> tuple[date, time, time] | None:
    """Consume the pending ask (returns None if nothing is armed)."""
    return _pending.pop(chat_id, None)


def cancel(chat_id: int) -> None:
    """Abort any pending ask (also used by /cancel)."""
    _pending.pop(chat_id, None)
