"""add gap plans

Revision ID: 0f2a1c3e5b7d
Revises: 877f75d86dce
Create Date: 2026-08-07 12:00:00.000000

Per-gap plans for Slice M (the "one rule"): the bot asks what the user
will do in each free gap, stores the answer, and quotes it back in a
mid-gap reminder.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "0f2a1c3e5b7d"
down_revision: Union[str, Sequence[str], None] = "877f75d86dce"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "gap_plans",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("chat_id", sa.BigInteger(), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("gap_start", sa.Time(), nullable=False),
        sa.Column("gap_end", sa.Time(), nullable=False),
        sa.Column("plan_text", sa.Text(), nullable=False),
        sa.Column("reminded", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "chat_id", "day", "gap_start", name="uq_gap_plan_chat_day_start"
        ),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table("gap_plans")
