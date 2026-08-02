"""Personal daily activity goals (Slice H) — e.g. 'DSA 4h/day', 'Japanese 30min/day'.

These are self-study goals, deliberately NOT college classes: no attendance
is tracked. The deterministic core schedules them into free gaps.
"""

from datetime import datetime

from sqlalchemy import DateTime, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from models.base import Base


class DailyActivity(Base):
    """A personal goal the user wants to hit every day, scheduled into free gaps."""

    __tablename__ = "daily_activities"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    minutes_per_day: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, nullable=False)

    def __repr__(self) -> str:
        return f"<DailyActivity(name='{self.name}', minutes_per_day={self.minutes_per_day})>"
