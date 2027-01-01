"""add major incidents

Revision ID: d7f9b1c3e468
Revises: c6e8a0b2d357
Create Date: 2026-12-31 00:00:00.000000

"""
import sqlalchemy as sa
from alembic import op

revision = "d7f9b1c3e468"
down_revision = "c6e8a0b2d357"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "incidentes_masivos",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("ticket_id", sa.BigInteger(), nullable=False),
        sa.Column("aviso", sa.String(length=300), nullable=False),
        sa.Column("creado_por_usuario_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "fecha_inicio", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("fecha_fin", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finalizado_por_usuario_id", sa.BigInteger(), nullable=True),
        sa.ForeignKeyConstraint(["ticket_id"], ["tickets.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["creado_por_usuario_id"], ["usuarios.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["finalizado_por_usuario_id"], ["usuarios.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "uq_incidentes_masivos_vigente",
        "incidentes_masivos",
        ["ticket_id"],
        unique=True,
        postgresql_where=sa.text("fecha_fin IS NULL"),
    )


def downgrade():
    op.drop_table("incidentes_masivos")
