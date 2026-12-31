"""create article versions

El historial de versiones de los artículos (EVO-04). Cada artículo que ya existe queda con una
primera versión: lo que dice ahora.

Revision ID: a9d3f6b1c752
Revises: f7a1c5e9d248
Create Date: 2026-12-31

"""
import sqlalchemy as sa
from alembic import op

revision = "a9d3f6b1c752"
down_revision = "f7a1c5e9d248"
branch_labels = None
depends_on = None

TABLE = "articulos_conocimiento_versiones"


def upgrade():
    op.create_table(
        TABLE,
        sa.Column("articulo_id", sa.BigInteger(), nullable=False),
        sa.Column("numero", sa.Integer(), nullable=False),
        sa.Column("titulo", sa.String(length=200), nullable=False),
        sa.Column("contenido", sa.Text(), nullable=False),
        sa.Column("visibilidad", sa.String(length=10), nullable=False),
        sa.Column("motivo", sa.Text(), nullable=True),
        sa.Column(
            "fecha_hora", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("usuario_id", sa.BigInteger(), nullable=False),
        sa.CheckConstraint("numero >= 1", name="ck_articulos_versiones_numero"),
        sa.ForeignKeyConstraint(
            ["articulo_id"], ["articulos_conocimiento.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["usuario_id"], ["usuarios.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("articulo_id", "numero"),
    )
    op.execute(
        f"INSERT INTO {TABLE} "
        "(articulo_id, numero, titulo, contenido, visibilidad, fecha_hora, usuario_id) "
        "SELECT id, 1, titulo, contenido, visibilidad, "
        "coalesce(fecha_modificacion, fecha_creacion), "
        "coalesce(usuario_modificacion_id, autor_usuario_id) FROM articulos_conocimiento"
    )


def downgrade():
    op.drop_table(TABLE)
