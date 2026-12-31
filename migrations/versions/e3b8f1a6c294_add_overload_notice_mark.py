"""add overload notice mark

Revision ID: e3b8f1a6c294
Revises: d7a2e9c4b163
Create Date: 2026-12-31 00:00:00.000000

"""
import sqlalchemy as sa
from alembic import op

revision = "e3b8f1a6c294"
down_revision = "d7a2e9c4b163"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "usuarios", sa.Column("fecha_aviso_sobrecarga", sa.DateTime(timezone=True), nullable=True)
    )


def downgrade():
    op.drop_column("usuarios", "fecha_aviso_sobrecarga")
