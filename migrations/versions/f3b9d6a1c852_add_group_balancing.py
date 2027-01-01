"""add group balancing

Revision ID: f3b9d6a1c852
Revises: e1a7c4d2b938
Create Date: 2026-12-31 00:00:00.000000

"""
import sqlalchemy as sa
from alembic import op

revision = "f3b9d6a1c852"
down_revision = "e1a7c4d2b938"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "grupos",
        sa.Column("reparto_automatico", sa.Boolean(), server_default=sa.false(), nullable=False),
    )


def downgrade():
    op.drop_column("grupos", "reparto_automatico")
