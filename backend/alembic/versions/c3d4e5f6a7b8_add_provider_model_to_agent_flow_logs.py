"""add_provider_model_to_agent_flow_logs

Revision ID: c3d4e5f6a7b8
Revises: b2c3d4e5f6a7
Create Date: 2026-04-09 00:00:00.000000

"""

from alembic import op
import sqlalchemy as sa

revision = 'c3d4e5f6a7b8'
down_revision = 'b2c3d4e5f6a7'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        'agent_flow_logs',
        sa.Column('llm_provider', sa.String(32), nullable=True),
    )
    op.add_column(
        'agent_flow_logs',
        sa.Column('llm_model', sa.String(128), nullable=True),
    )
    op.create_index('ix_agent_flow_provider', 'agent_flow_logs', ['llm_provider'])


def downgrade() -> None:
    op.drop_index('ix_agent_flow_provider', table_name='agent_flow_logs')
    op.drop_column('agent_flow_logs', 'llm_model')
    op.drop_column('agent_flow_logs', 'llm_provider')
