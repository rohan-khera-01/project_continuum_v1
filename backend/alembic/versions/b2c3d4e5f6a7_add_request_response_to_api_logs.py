"""add_request_response_to_api_logs

Revision ID: b2c3d4e5f6a7
Revises: a1b2c3d4e5f6
Create Date: 2026-04-09 00:00:00.000000

"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

# revision identifiers, used by Alembic.
revision = 'b2c3d4e5f6a7'
down_revision = 'a1b2c3d4e5f6'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        'api_request_logs',
        sa.Column('user_agent', sa.Text(), nullable=True),
    )
    op.add_column(
        'api_request_logs',
        sa.Column('query_params', JSONB(), nullable=True),
    )
    op.add_column(
        'api_request_logs',
        sa.Column('request_body', JSONB(), nullable=True),
    )
    op.add_column(
        'api_request_logs',
        sa.Column('response_body', JSONB(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column('api_request_logs', 'response_body')
    op.drop_column('api_request_logs', 'request_body')
    op.drop_column('api_request_logs', 'query_params')
    op.drop_column('api_request_logs', 'user_agent')
