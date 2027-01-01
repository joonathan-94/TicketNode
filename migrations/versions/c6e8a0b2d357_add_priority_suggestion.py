"""add priority suggestion

Revision ID: c6e8a0b2d357
Revises: b5d7f9a1c246
Create Date: 2026-12-31 00:00:00.000000

"""
import sqlalchemy as sa
from alembic import op

revision = "c6e8a0b2d357"
down_revision = "b5d7f9a1c246"
branch_labels = None
depends_on = None


def upgrade():
    for name in ("impacto", "urgencia"):
        op.add_column("tickets", sa.Column(name, sa.SmallInteger(), nullable=True))
        op.create_check_constraint(f"ck_tickets_{name}", "tickets", f"{name} BETWEEN 1 AND 3")

    op.create_table(
        "matriz_prioridad",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("impacto", sa.SmallInteger(), nullable=False),
        sa.Column("urgencia", sa.SmallInteger(), nullable=False),
        sa.Column("prioridad_id", sa.BigInteger(), nullable=False),
        sa.Column("usuario_modificacion_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "fecha_modificacion",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint("impacto BETWEEN 1 AND 3", name="ck_matriz_prioridad_impacto"),
        sa.CheckConstraint("urgencia BETWEEN 1 AND 3", name="ck_matriz_prioridad_urgencia"),
        sa.ForeignKeyConstraint(["prioridad_id"], ["prioridades.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["usuario_modificacion_id"], ["usuarios.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("impacto", "urgencia", name="uq_matriz_prioridad_celda"),
    )


def downgrade():
    op.drop_table("matriz_prioridad")

    for name in ("urgencia", "impacto"):
        op.drop_constraint(f"ck_tickets_{name}", "tickets", type_="check")
        op.drop_column("tickets", name)
