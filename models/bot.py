from datetime import datetime

from sqlalchemy import BigInteger, DateTime, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from models.base import Base


class BotState(Base):
    """Simple key-value settings (e.g. silent mode)."""

    __tablename__ = "bot_state"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[str] = mapped_column(String(255), nullable=False)


class ConversationMessage(Base):
    """One turn of /ask conversation memory (Slice G, read-only assistant).

    role follows the ChatGroq tuple convention: "human" | "assistant" (see
    agents/assistant.py). Storing the chat history is memory, not an action
    — the /ask agent itself never writes academic data.
    """

    __tablename__ = "conversation_messages"

    id: Mapped[int] = mapped_column(primary_key=True)
    chat_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    role: Mapped[str] = mapped_column(String(20), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, nullable=False)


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
    # NOTE: written by bot/triggers._mark_event as LOCAL time (app.time.now)
    # so the daily-proactive-budget window (computed from the same local
    # clock) never miscounts near midnight. Always pass created_at explicitly;
    # this default is UTC and must not be relied on for budget rows.
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, nullable=False)
