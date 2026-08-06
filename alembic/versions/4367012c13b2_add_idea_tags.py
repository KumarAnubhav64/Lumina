"""add idea tags

Revision ID: 4367012c13b2
Revises: 12842e660635
Create Date: 2026-08-06 15:46:55.693236

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '4367012c13b2'
down_revision: Union[str, Sequence[str], None] = '12842e660635'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add the canonical tags column to ideas (JSON list, empty by default)."""
    op.add_column(
        'ideas',
        sa.Column(
            'tags', sa.JSON(), nullable=False, server_default=sa.text("'[]'")
        ),
    )


def downgrade() -> None:
    """Drop the tags column."""
    op.drop_column('ideas', 'tags')
