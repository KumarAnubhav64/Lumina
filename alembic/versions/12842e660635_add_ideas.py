"""add ideas

Revision ID: 12842e660635
Revises: d4b2f8a1c6e3
Create Date: 2026-08-06 15:32:27.555527

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '12842e660635'
down_revision: Union[str, Sequence[str], None] = 'd4b2f8a1c6e3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create the idea-inbox table (ADHD brain dump)."""
    op.create_table(
        'ideas',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('chat_id', sa.BigInteger(), nullable=False),
        sa.Column('content', sa.Text(), nullable=False),
        sa.Column('photo_file_id', sa.String(length=255), nullable=True),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_ideas_chat_id'), 'ideas', ['chat_id'], unique=False)


def downgrade() -> None:
    """Drop the idea-inbox table."""
    op.drop_index(op.f('ix_ideas_chat_id'), table_name='ideas')
    op.drop_table('ideas')
