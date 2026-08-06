"""In-memory state for idea flows — editing and photo capture.

- Tapping ✏️ on a capture arms an edit: the next text message replaces that
  idea's content.
- /idea photo arms a photo capture: the next photo is saved as an idea
  (caption becomes the text). Photos are otherwise ignored — saving is
  command-gated, never auto.

State is lost on restart, which is fine — the user just re-taps / re-runs
(harmless: nothing was written).
"""

from __future__ import annotations

_editing: dict[int, int] = {}  # chat_id -> idea_id
_awaiting_photo: set[int] = set()  # chat_ids waiting for an idea photo


def begin_edit(chat_id: int, idea_id: int) -> None:
    """Arm an edit: the next text message rewrites idea_id's content."""
    _editing[chat_id] = idea_id


def editing_idea(chat_id: int) -> int | None:
    return _editing.get(chat_id)


def finish_edit(chat_id: int) -> None:
    _editing.pop(chat_id, None)


def begin_photo(chat_id: int) -> None:
    """Arm a photo capture (/idea photo): the next photo becomes an idea."""
    _awaiting_photo.add(chat_id)


def awaiting_photo(chat_id: int) -> bool:
    return chat_id in _awaiting_photo


def photo_received(chat_id: int) -> None:
    _awaiting_photo.discard(chat_id)


def cancel(chat_id: int) -> None:
    """Abort any armed edit or photo capture (also used by /cancel)."""
    _editing.pop(chat_id, None)
    _awaiting_photo.discard(chat_id)
