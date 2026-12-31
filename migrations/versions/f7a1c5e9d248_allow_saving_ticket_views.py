"""allow saving ticket views

Las vistas guardadas del listado de tickets (EVO-42) usan la tabla de las de proyectos:
`proyecto_id` pasa a ser opcional.

Revision ID: f7a1c5e9d248
Revises: e6c9a4d2b713
Create Date: 2026-12-31

"""
import sqlalchemy as sa
from alembic import op

revision = "f7a1c5e9d248"
down_revision = "e6c9a4d2b713"
branch_labels = None
depends_on = None

TABLE = "vistas_guardadas"
KINDS = "ck_vistas_guardadas_vista"


def upgrade():
    op.alter_column(TABLE, "proyecto_id", existing_type=sa.BigInteger(), nullable=True)
    op.drop_constraint(KINDS, TABLE, type_="check")
    op.create_check_constraint(
        KINDS, TABLE, "vista IN ('lista', 'tablero', 'tabla', 'gantt', 'tickets')"
    )
    op.create_check_constraint(
        "ck_vistas_guardadas_proyecto", TABLE, "(proyecto_id IS NULL) = (vista = 'tickets')"
    )
    op.create_check_constraint(
        "ck_vistas_guardadas_personal", TABLE, "proyecto_id IS NOT NULL OR NOT compartida"
    )
    op.create_index(
        "uq_vistas_guardadas_tickets",
        TABLE,
        ["usuario_id", sa.text("lower(nombre)")],
        unique=True,
        postgresql_where=sa.text("proyecto_id IS NULL"),
    )


def downgrade():
    # Las vistas de tickets no caben en el esquema anterior: son preferencias y se borran.
    op.execute("DELETE FROM vistas_guardadas WHERE proyecto_id IS NULL")
    op.drop_index("uq_vistas_guardadas_tickets", table_name=TABLE)
    op.drop_constraint("ck_vistas_guardadas_personal", TABLE, type_="check")
    op.drop_constraint("ck_vistas_guardadas_proyecto", TABLE, type_="check")
    op.drop_constraint(KINDS, TABLE, type_="check")
    op.create_check_constraint(KINDS, TABLE, "vista IN ('lista', 'tablero', 'tabla', 'gantt')")
    op.alter_column(TABLE, "proyecto_id", existing_type=sa.BigInteger(), nullable=False)
