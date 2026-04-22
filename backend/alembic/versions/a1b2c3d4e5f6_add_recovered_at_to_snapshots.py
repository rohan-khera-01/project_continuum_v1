"""add_recovered_at_to_snapshots

Revision ID: a1b2c3d4e5f6
Revises: 9eae88f3ccfe
Create Date: 2026-04-02 00:00:00.000000

Adds recovered_at timestamp to project_snapshots so we can distinguish
server-restart-interrupted failures from genuine pipeline failures.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = 'a1b2c3d4e5f6'
down_revision: Union[str, None] = '9eae88f3ccfe'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        'project_snapshots',
        sa.Column('recovered_at', sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column('project_snapshots', 'recovered_at')
