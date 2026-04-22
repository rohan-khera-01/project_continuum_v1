"""add chunk_summaries to project_files

Revision ID: f6a7b8c9d0e1
Revises: e5f6a7b8c9d0
Create Date: 2026-04-10 00:00:00.000000
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = 'f6a7b8c9d0e1'
down_revision = 'e5f6a7b8c9d0'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        'project_files',
        sa.Column('chunk_summaries', JSONB, nullable=True),
    )


def downgrade() -> None:
    op.drop_column('project_files', 'chunk_summaries')
