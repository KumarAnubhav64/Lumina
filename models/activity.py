"""Personal daily activity goals (Slice H/I) — e.g. 'DSA 4h/day', 'Japanese 30min/day'.

These are self-study goals, deliberately NOT college classes: no attendance
is tracked. The deterministic core schedules them into free gaps.

Slice I (negotiation): every goal may carry a minimum-viable-effort floor
(`min_minutes_per_day`). When the full goal can't fit a day's free time,
the scheduler renegotiates down to the floor instead of giving up; a busy
day scales every goal to 50%. Plans are computed on demand, so a timetable
change automatically renegotiates the plan.
"""

from datetime import datetime

from sqlalchemy import DateTime, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from models.base import Base


class DailyActivity(Base):
    """A personal goal the user wants to hit every day, scheduled into free gaps.

    `min_minutes_per_day` is the viable floor for negotiation (Slice I):
    None → a default of max(15, minutes_per_day // 4) applies.
    """

    __tablename__ = "daily_activities"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    minutes_per_day: Mapped[int] = mapped_column(Integer, nullable=False)
    min_minutes_per_day: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, nullable=False)

    def __repr__(self) -> str:
        return f"<DailyActivity(name='{self.name}', minutes_per_day={self.minutes_per_day})>"
