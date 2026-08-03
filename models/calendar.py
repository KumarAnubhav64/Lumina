"""Academic calendar events — holidays, exam dates, special days.

Ingested by text (/calendar add) or by photo (vision extraction → confirm),
then respected by the deterministic core: a HOLIDAY makes that date a free
day in the activity plan and status view.
"""

from datetime import date, datetime

from sqlalchemy import Date, DateTime, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from models.base import Base


class CalendarEvent(Base):
    """One dated event on the academic calendar."""

    __tablename__ = "calendar_events"
    __table_args__ = (
        UniqueConstraint("event_date", "title", name="uq_calendar_event_date_title"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    event_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    # HOLIDAY | EXAM | OTHER — HOLIDAY makes the date free in the plan.
    kind: Mapped[str] = mapped_column(String(20), default="OTHER", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, nullable=False)

    def __repr__(self) -> str:
        return f"<CalendarEvent(date={self.event_date}, title={self.title!r}, kind={self.kind})>"
