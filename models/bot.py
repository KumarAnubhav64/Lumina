from datetime import datetime

from sqlalchemy import DateTime, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from models.base import Base


class BotState(Base):
    """Simple key-value settings (e.g. silent mode)."""

    __tablename__ = "bot_state"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[str] = mapped_column(String(255), nullable=False)


class InteractionLog(Base):
    """One row per bot event, used for dedupe and the nudge budget (§17.3).

    event_type: attendance_prompt | gap_nudge | risk_alert | ...
    key: natural unique key, e.g. "2026-08-03|DBMS301|10:00" or "2026-08-03"
    """

    __tablename__ = "interaction_logs"
    __table_args__ = (
        UniqueConstraint("event_type", "key", name="uq_interaction_type_key"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    event_type: Mapped[str] = mapped_column(String(50), nullable=False)
    key: Mapped[str] = mapped_column(String(120), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, nullable=False)
