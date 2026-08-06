"""The idea inbox — Lumina's ADHD-friendly "brain dump".

Zero-friction capture: any text message or photo that isn't part of another
flow is saved here instantly (the moment of motivation is fleeting — typing
a command kills it). Photos are stored as Telegram file_ids (free-tier
friendly: the image lives on Telegram's CDN, never on our disk).

Ideas are `open` or `done` and resurface ONLY on demand (/ideas, /inspire,
/status count) — no nagging (nudge discipline, design.md §17.3).
`content` is the user's plan text, kept as-is (markdown-shaped).
"""

from datetime import datetime

from sqlalchemy import JSON, BigInteger, DateTime, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from models.base import Base


class Idea(Base):
    """One captured thought — text, photo, or both."""

    __tablename__ = "ideas"

    id: Mapped[int] = mapped_column(primary_key=True)
    chat_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    # The plan text (may be empty when the idea is a bare photo).
    content: Mapped[str] = mapped_column(Text, nullable=False)
    # Telegram file_id of the attached photo (None when none).
    photo_file_id: Mapped[str | None] = mapped_column(String(255))
    # Canonical tags (e.g. ['project', 'study']) — auto-extracted from
    # #hashtags in the content, or set manually with /idea tag.
    tags: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    # Obsidian-style nested folder path (e.g. 'projects/app-ideas'); the
    # empty string is the Inbox (root of the vault). Set with /idea folder.
    folder: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    # open | done — done ideas stay listed but stop counting toward "open".
    status: Mapped[str] = mapped_column(String(20), default="open", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.now, onupdate=datetime.now, nullable=False
    )

    def __repr__(self) -> str:
        return f"<Idea(id={self.id}, status={self.status!r}, content={self.content[:30]!r})>"
