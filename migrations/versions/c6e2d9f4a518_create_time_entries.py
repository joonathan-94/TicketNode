"""create time entries

Revision ID: c6e2d9f4a518
Revises: b5d1c8e3f497
Create Date: 2026-12-31 00:00:00.000000

"""
import sqlalchemy as sa
from alembic import op

revision = "c6e2d9f4a518"
down_revision = "b5d1c8e3f497"
branch_labels = None
depends_on = None


def _key(name, table, *, nullable=False):
    return (
        sa.Column(name, sa.BigInteger(), nullable=nullable),
        sa.ForeignKeyConstraint([name], [f"{table}.id"], ondelete="RESTRICT"),
    )


def upgrade():
    op.create_table(
        "registros_tiempo",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        *_key("ticket_id", "tickets"),
        *_key("usuario_id", "usuarios"),
        *_key("registrado_por_usuario_id", "usuarios"),
        sa.Column("minutos", sa.Integer(), nullable=False),
        sa.Column("fecha", sa.Date(), nullable=False),
        sa.Column("nota", sa.String(200), nullable=True),
        *_key("reemplaza_id", "registros_tiempo", nullable=True),
        sa.Column(
            "fecha_registro",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint("minutos BETWEEN 0 AND 1440", name="ck_registros_tiempo_minutos"),
        sa.CheckConstraint(
            "minutos > 0 OR reemplaza_id IS NOT NULL", name="ck_registros_tiempo_anulacion"
        ),
        sa.UniqueConstraint("reemplaza_id", name="uq_registros_tiempo_reemplaza"),
    )
    op.create_index("ix_registros_tiempo_ticket_id", "registros_tiempo", ["ticket_id"])
    op.create_index(
        "ix_registros_tiempo_usuario_fecha", "registros_tiempo", ["usuario_id", "fecha"]
    )


def downgrade():
    op.drop_table("registros_tiempo")
