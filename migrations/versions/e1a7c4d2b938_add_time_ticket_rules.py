"""add time ticket rules

Revision ID: e1a7c4d2b938
Revises: d8f3a1b6c729
Create Date: 2026-12-31 00:00:00.000000

"""
import sqlalchemy as sa
from alembic import op

revision = "e1a7c4d2b938"
down_revision = "d8f3a1b6c729"
branch_labels = None
depends_on = None

_TABLE = "reglas_ticket"
_SOME_ACTION = "num_nonnulls(grupo_id, tecnico_id) >= 1 OR avisar_supervisores"


def upgrade():
    op.add_column(
        _TABLE,
        sa.Column("disparador", sa.String(20), server_default="AL_CREAR", nullable=False),
    )
    op.add_column(_TABLE, sa.Column("estado_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        "reglas_ticket_estado_id_fkey", _TABLE, "estados", ["estado_id"], ["id"],
        ondelete="RESTRICT",
    )
    op.add_column(_TABLE, sa.Column("horas", sa.SmallInteger(), nullable=True))

    for name in ("avisar_solicitantes", "avisar_tecnicos"):
        op.add_column(
            _TABLE, sa.Column(name, sa.Boolean(), server_default=sa.false(), nullable=False)
        )

    op.add_column(_TABLE, sa.Column("encendida_desde", sa.DateTime(timezone=True), nullable=True))
    op.drop_constraint("ck_reglas_ticket_alguna_accion", _TABLE, type_="check")
    op.create_check_constraint(
        "ck_reglas_ticket_alguna_accion",
        _TABLE,
        f"{_SOME_ACTION} OR avisar_solicitantes OR avisar_tecnicos",
    )
    op.create_check_constraint(
        "ck_reglas_ticket_disparador", _TABLE, "disparador IN ('AL_CREAR', 'TIEMPO_EN_ESTADO')"
    )
    op.create_check_constraint(
        "ck_reglas_ticket_segun_disparador",
        _TABLE,
        "CASE WHEN disparador = 'TIEMPO_EN_ESTADO' "
        "THEN num_nonnulls(estado_id, horas) = 2 AND num_nonnulls(grupo_id, tecnico_id) = 0 "
        "ELSE num_nonnulls(estado_id, horas) = 0 "
        "AND NOT (avisar_solicitantes OR avisar_tecnicos) END",
    )
    op.create_check_constraint("ck_reglas_ticket_horas", _TABLE, "horas BETWEEN 1 AND 2000")


def downgrade():
    # Las reglas por tiempo no caben en el esquema anterior.
    op.execute("DELETE FROM reglas_ticket WHERE disparador = 'TIEMPO_EN_ESTADO'")

    for name in ("horas", "segun_disparador", "disparador", "alguna_accion"):
        op.drop_constraint(f"ck_reglas_ticket_{name}", _TABLE, type_="check")

    for name in (
        "encendida_desde", "avisar_tecnicos", "avisar_solicitantes", "horas", "estado_id",
        "disparador",
    ):
        op.drop_column(_TABLE, name)

    op.create_check_constraint("ck_reglas_ticket_alguna_accion", _TABLE, _SOME_ACTION)
