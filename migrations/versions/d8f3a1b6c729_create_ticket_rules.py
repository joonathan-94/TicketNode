"""create ticket rules

Revision ID: d8f3a1b6c729
Revises: c6e2d9f4a518
Create Date: 2026-12-31 00:00:00.000000

"""
import sqlalchemy as sa
from alembic import op

revision = "d8f3a1b6c729"
down_revision = "c6e2d9f4a518"
branch_labels = None
depends_on = None


def _key(name, table, *, nullable=True):
    return (
        sa.Column(name, sa.BigInteger(), nullable=nullable),
        sa.ForeignKeyConstraint([name], [f"{table}.id"], ondelete="RESTRICT"),
    )


def upgrade():
    op.create_table(
        "reglas_ticket",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("nombre", sa.String(80), nullable=False),
        sa.Column("orden", sa.SmallInteger(), nullable=False),
        *_key("categoria_id", "categorias"),
        *_key("prioridad_id", "prioridades"),
        *_key("ubicacion_id", "ubicaciones"),
        *_key("grupo_id", "grupos"),
        *_key("tecnico_id", "usuarios"),
        sa.Column("avisar_supervisores", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("encendida", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("activo", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column(
            "fecha_creacion",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        *_key("usuario_creacion_id", "usuarios", nullable=False),
        sa.Column("fecha_modificacion", sa.DateTime(timezone=True), nullable=True),
        *_key("usuario_modificacion_id", "usuarios"),
        sa.CheckConstraint("nombre ~ '\\S'", name="ck_reglas_ticket_nombre_no_vacio"),
        sa.CheckConstraint("orden BETWEEN 1 AND 999", name="ck_reglas_ticket_orden"),
        sa.CheckConstraint(
            "num_nonnulls(grupo_id, tecnico_id) >= 1 OR avisar_supervisores",
            name="ck_reglas_ticket_alguna_accion",
        ),
        sa.CheckConstraint("activo OR NOT encendida", name="ck_reglas_ticket_encendida"),
    )
    op.create_index(
        "uq_reglas_ticket_nombre_lower",
        "reglas_ticket",
        [sa.text("lower(nombre)")],
        unique=True,
        postgresql_where=sa.text("activo"),
    )


def downgrade():
    op.drop_table("reglas_ticket")
