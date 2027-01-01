"""add ticket kind

Revision ID: b5d7f9a1c246
Revises: a2c4e6f8b135
Create Date: 2026-12-31 00:00:00.000000

"""
import sqlalchemy as sa
from alembic import op

revision = "b5d7f9a1c246"
down_revision = "a2c4e6f8b135"
branch_labels = None
depends_on = None


def upgrade():
    # Los tickets que ya existen quedan como incidentes (docs/06, RN-297).
    op.add_column(
        "tickets",
        sa.Column("tipo", sa.String(length=20), server_default="INCIDENTE", nullable=False),
    )
    op.create_check_constraint(
        "ck_tickets_tipo", "tickets", "tipo IN ('INCIDENTE', 'REQUERIMIENTO')"
    )


def downgrade():
    op.drop_constraint("ck_tickets_tipo", "tickets", type_="check")
    op.drop_column("tickets", "tipo")
