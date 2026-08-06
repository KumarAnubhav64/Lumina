"""DB bridge for the idea inbox (ADHD-friendly brain dump).

Thin layer: CRUD on the `ideas` table. Ideas are captured zero-friction
(any unhandled text message or photo) and managed with one-tap inline
buttons or /idea commands. Tags are canonical `#hashtags` — auto-extracted
from the content on every create/edit, or overridden manually with
/idea tag (the pure string logic lives in `logic.tags`). Nothing here
nudges — ideas resurface only on demand (nudge discipline, design.md §17.3).
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from logic.tags import extract_tags, normalize_tag, normalize_tags
from models.idea import Idea

OPEN = "open"
DONE = "done"


def list_ideas(
    db: Session,
    chat_id: int,
    status: str | None = None,
    tag: str | None = None,
) -> list[Idea]:
    """A chat's ideas: open first, then newest-first.

    `status` filters to open or done only (no filtering when omitted);
    `tag` keeps only ideas carrying that tag. The tag filter runs in Python
    after the SQL sort (single-user MVP — idea counts are small), so it
    works identically on SQLite and Postgres JSON columns.
    """
    query = db.query(Idea).filter(Idea.chat_id == chat_id)
    if status in (OPEN, DONE):
        query = query.filter(Idea.status == status)
    else:
        # Open ideas first, then most-recent (a boolean sorts False < True).
        query = query.order_by((Idea.status == DONE), Idea.created_at.desc(), Idea.id.desc())
    rows = query.all()
    if tag:
        wanted = normalize_tag(tag)
        rows = [r for r in rows if wanted and wanted in (r.tags or [])]
    return rows


def get_idea(db: Session, chat_id: int, idea_id: int) -> Idea | None:
    return db.query(Idea).filter(Idea.id == idea_id, Idea.chat_id == chat_id).first()


def create_idea(
    db: Session,
    chat_id: int,
    content: str,
    photo_file_id: str | None = None,
) -> Idea:
    """Save an idea; tags are auto-extracted from #hashtags in the content.

    Raises ValueError if both text and photo are missing.
    """
    cleaned = content.strip()
    if not cleaned and not photo_file_id:
        raise ValueError("Idea text cannot be empty.")
    idea = Idea(
        chat_id=chat_id,
        content=cleaned,
        photo_file_id=photo_file_id or None,
        tags=list(extract_tags(cleaned)),
        status=OPEN,
    )
    db.add(idea)
    db.commit()
    return idea


def update_idea(
    db: Session,
    chat_id: int,
    idea_id: int,
    *,
    content: str | None = None,
    status: str | None = None,
) -> Idea | None:
    """Change an idea's text and/or status. Returns None if it doesn't exist;
    raises ValueError on an empty text or an unknown status."""
    idea = get_idea(db, chat_id, idea_id)
    if idea is None:
        return None
    if content is not None:
        cleaned = content.strip()
        if not cleaned:
            raise ValueError("Idea text cannot be empty.")
        idea.content = cleaned
        # Tags merge, never wipe: manual /idea tag tags survive an edit and
        # new #hashtags in the text are added. (Removing a hashtag keeps its
        # tag until the user clears/overrides with /idea tag — a friendly,
        # lossless rule: an edit is a typo fix, not a retagging.)
        idea.tags = sorted(set(idea.tags or []) | set(extract_tags(cleaned)))
    if status is not None:
        if status not in (OPEN, DONE):
            raise ValueError(f"Status must be '{OPEN}' or '{DONE}'.")
        idea.status = status
    if content is None and status is None:
        return idea  # nothing changed — skip the pointless commit
    db.commit()
    return idea


def set_tags(db: Session, chat_id: int, idea_id: int, raw_tags: list[str]) -> Idea | None:
    """Manually replace an idea's tags (empty list clears them).

    For photo-only ideas (no text to hold hashtags) and for fixing tags.
    Content edits *merge* new hashtags in rather than wiping this override.
    Returns None if the idea doesn't exist.
    """
    idea = get_idea(db, chat_id, idea_id)
    if idea is None:
        return None
    idea.tags = list(normalize_tags(raw_tags))
    db.commit()
    return idea


def toggle_idea(db: Session, chat_id: int, idea_id: int) -> Idea | None:
    """Flip an idea between open and done. Returns None if it doesn't exist."""
    idea = get_idea(db, chat_id, idea_id)
    if idea is None:
        return None
    idea.status = DONE if idea.status == OPEN else OPEN
    db.commit()
    return idea


def delete_idea(db: Session, chat_id: int, idea_id: int) -> bool:
    """Delete an idea; returns False if it didn't exist."""
    idea = get_idea(db, chat_id, idea_id)
    if idea is None:
        return False
    db.delete(idea)
    db.commit()
    return True


def count_open(db: Session, chat_id: int) -> int:
    """How many ideas are still open (the /status brain line)."""
    return (
        db.query(Idea)
        .filter(Idea.chat_id == chat_id, Idea.status == OPEN)
        .count()
    )
