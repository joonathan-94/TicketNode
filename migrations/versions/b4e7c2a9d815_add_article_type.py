"""add article type

Guías paso a paso y runbooks de diagnóstico (EVO-03). Los artículos existentes quedan como
artículos.

Revision ID: b4e7c2a9d815
Revises: a9d3f6b1c752
Create Date: 2026-12-31

"""
import sqlalchemy as sa
from alembic import op

revision = "b4e7c2a9d815"
down_revision = "a9d3f6b1c752"
branch_labels = None
depends_on = None

TABLE = "articulos_conocimiento"


def upgrade():
    op.add_column(
        TABLE, sa.Column("tipo", sa.String(length=10), server_default="ARTICULO", nullable=False)
    )
    op.create_check_constraint(
        "ck_articulos_conocimiento_tipo", TABLE, "tipo IN ('ARTICULO', 'GUIA', 'RUNBOOK')"
    )
    op.create_check_constraint(
        "ck_articulos_conocimiento_runbook_privado",
        TABLE,
        "tipo <> 'RUNBOOK' OR visibilidad = 'PRIVADO'",
    )


def downgrade():
    op.drop_constraint("ck_articulos_conocimiento_runbook_privado", TABLE, type_="check")
    op.drop_constraint("ck_articulos_conocimiento_tipo", TABLE, type_="check")
    op.drop_column(TABLE, "tipo")
