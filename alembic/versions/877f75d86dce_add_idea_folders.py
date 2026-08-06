"""add idea folders

Revision ID: 877f75d86dce
Revises: 4367012c13b2
Create Date: 2026-08-06 21:47:06.862909

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '877f75d86dce'
down_revision: Union[str, Sequence[str], None] = '4367012c13b2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add the folder column to ideas (empty string = Inbox)."""
    op.add_column(
        'ideas',
        sa.Column(
            'folder', sa.String(200), nullable=False, server_default=sa.text("''")
        ),
    )


def downgrade() -> None:
    """Drop the folder column."""
    op.drop_column('ideas', 'folder')
