"""create shifts

Revision ID: a2c4e6f8b135
Revises: f3b9d6a1c852
Create Date: 2026-12-31 00:00:00.000000

"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "a2c4e6f8b135"
down_revision = "f3b9d6a1c852"
branch_labels = None
depends_on = None


def _key(name, table, *, nullable=False, **options):
    return (
        sa.Column(name, sa.BigInteger(), nullable=nullable, **options),
        sa.ForeignKeyConstraint([name], [f"{table}.id"], ondelete="RESTRICT"),
    )


def _created():
    return sa.Column(
        "fecha_creacion", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
    )


def _active():
    return sa.Column("activo", sa.Boolean(), server_default=sa.true(), nullable=False)


def upgrade():
    op.add_column(
        "grupos",
        sa.Column("reparto_por_turnos", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.create_table(
        "turnos",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        *_key("grupo_id", "grupos"),
        sa.Column("nombre", sa.String(80), nullable=False),
        sa.Column("dias", postgresql.ARRAY(sa.SmallInteger()), nullable=False),
        sa.Column("hora_inicio", sa.Time(), nullable=False),
        sa.Column("hora_fin", sa.Time(), nullable=False),
        sa.Column("cubre_feriados", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("rota_cada", sa.SmallInteger(), nullable=True),
        sa.Column("fecha_inicio", sa.Date(), nullable=True),
        _active(),
        _created(),
        *_key("usuario_creacion_id", "usuarios"),
        sa.Column("fecha_modificacion", sa.DateTime(timezone=True), nullable=True),
        *_key("usuario_modificacion_id", "usuarios", nullable=True),
        sa.CheckConstraint("nombre ~ '\\S'", name="ck_turnos_nombre_no_vacio"),
        sa.CheckConstraint(
            "cardinality(dias) >= 1 AND dias <@ ARRAY[1,2,3,4,5,6,7]::smallint[]",
            name="ck_turnos_dias",
        ),
        sa.CheckConstraint("rota_cada BETWEEN 1 AND 12", name="ck_turnos_rota_cada"),
        sa.CheckConstraint(
            "num_nonnulls(rota_cada, fecha_inicio) IN (0, 2)", name="ck_turnos_rotacion"
        ),
    )
    op.create_index("ix_turnos_grupo_id", "turnos", ["grupo_id"])
    op.create_table(
        "turnos_personas",
        *_key("turno_id", "turnos", primary_key=True),
        *_key("usuario_id", "usuarios", primary_key=True),
        sa.Column("posicion", sa.SmallInteger(), nullable=False),
    )
    op.create_table(
        "reemplazos_turno",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        *_key("turno_id", "turnos"),
        sa.Column("fecha", sa.Date(), nullable=False),
        *_key("titular_id", "usuarios"),
        *_key("reemplazo_id", "usuarios"),
        _active(),
        _created(),
        *_key("usuario_creacion_id", "usuarios"),
        sa.CheckConstraint("titular_id <> reemplazo_id", name="ck_reemplazos_turno_distintos"),
    )
    op.create_index(
        "uq_reemplazos_turno_vigente",
        "reemplazos_turno",
        ["turno_id", "fecha", "titular_id"],
        unique=True,
        postgresql_where=sa.text("activo"),
    )


def downgrade():
    op.drop_table("reemplazos_turno")
    op.drop_table("turnos_personas")
    op.drop_table("turnos")
    op.drop_column("grupos", "reparto_por_turnos")
