"""create canned replies

Revision ID: c4a7d2e9f581
Revises: b8e5f2a7c394
Create Date: 2026-12-31

"""
import sqlalchemy as sa
from alembic import op

revision = "c4a7d2e9f581"
down_revision = "b8e5f2a7c394"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "respuestas_predefinidas",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("titulo", sa.String(), nullable=False),
        sa.Column("texto", sa.Text(), nullable=False),
        sa.Column("activo", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("fecha_creacion", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("usuario_creacion_id", sa.BigInteger(), nullable=True),
        sa.Column("fecha_modificacion", sa.DateTime(timezone=True), nullable=True),
        sa.Column("usuario_modificacion_id", sa.BigInteger(), nullable=True),
        sa.ForeignKeyConstraint(["usuario_creacion_id"], ["usuarios.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["usuario_modificacion_id"], ["usuarios.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "uq_respuestas_predefinidas_titulo_lower",
        "respuestas_predefinidas",
        [sa.text("lower(titulo)")],
        unique=True,
    )


def downgrade():
    op.drop_index("uq_respuestas_predefinidas_titulo_lower", table_name="respuestas_predefinidas")
    op.drop_table("respuestas_predefinidas")
