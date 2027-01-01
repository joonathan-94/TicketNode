"""add request forms

Revision ID: e8a0c2d4f579
Revises: d7f9b1c3e468
Create Date: 2026-12-31 00:00:00.000000

"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "e8a0c2d4f579"
down_revision = "d7f9b1c3e468"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "formularios_requerimiento",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("nombre", sa.String(length=80), nullable=False),
        sa.Column("descripcion", sa.String(length=200), nullable=True),
        sa.Column("categoria_id", sa.BigInteger(), nullable=False),
        sa.Column("campos", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("activo", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("usuario_modificacion_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "fecha_modificacion",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint("nombre ~ '\\S'", name="ck_formularios_requerimiento_nombre"),
        sa.ForeignKeyConstraint(["categoria_id"], ["categorias.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["usuario_modificacion_id"], ["usuarios.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "uq_formularios_requerimiento_nombre_lower",
        "formularios_requerimiento",
        [sa.text("lower(nombre)")],
        unique=True,
    )
    op.add_column("tickets", sa.Column("formulario_id", sa.BigInteger(), nullable=True))
    op.add_column(
        "tickets",
        sa.Column("datos_formulario", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.create_foreign_key(
        "fk_tickets_formulario_id",
        "tickets",
        "formularios_requerimiento",
        ["formulario_id"],
        ["id"],
        ondelete="RESTRICT",
    )


def downgrade():
    op.drop_constraint("fk_tickets_formulario_id", "tickets", type_="foreignkey")
    op.drop_column("tickets", "datos_formulario")
    op.drop_column("tickets", "formulario_id")
    op.drop_table("formularios_requerimiento")
