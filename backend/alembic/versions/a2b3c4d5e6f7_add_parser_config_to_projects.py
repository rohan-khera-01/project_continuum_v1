"""add parser_config to projects

Revision ID: a1b2c3d4e5f6
Revises: 93a047a84395
Create Date: 2026-04-16 15:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'a2b3c4d5e6f7'
down_revision: Union[str, None] = '93a047a84395'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Add parser_config column to projects table
    op.add_column('projects', sa.Column('parser_config', postgresql.JSONB(astext_type=sa.Text()), nullable=True))


def downgrade() -> None:
    # Remove parser_config column from projects table
    op.drop_column('projects', 'parser_config')
