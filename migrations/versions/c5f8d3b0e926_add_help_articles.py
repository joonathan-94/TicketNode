"""add help articles

Los textos de la ayuda que cambia el Administrador (EVO-06): el tipo AYUDA, su tema y si reemplaza
a un consejo de fábrica o se agregó para una audiencia.

Revision ID: c5f8d3b0e926
Revises: b4e7c2a9d815
Create Date: 2026-12-31

"""
import sqlalchemy as sa
from alembic import op

revision = "c5f8d3b0e926"
down_revision = "b4e7c2a9d815"
branch_labels = None
depends_on = None

TABLE = "articulos_conocimiento"
VERSIONS = "articulos_conocimiento_versiones"


def upgrade():
    op.add_column(TABLE, sa.Column("ayuda_tema", sa.String(length=30), nullable=True))
    op.add_column(TABLE, sa.Column("ayuda_clave", sa.String(length=80), nullable=True))
    op.add_column(TABLE, sa.Column("ayuda_audiencia", sa.String(length=15), nullable=True))
    op.drop_constraint("ck_articulos_conocimiento_tipo", TABLE, type_="check")
    op.create_check_constraint(
        "ck_articulos_conocimiento_tipo",
        TABLE,
        "tipo IN ('ARTICULO', 'GUIA', 'RUNBOOK', 'AYUDA')",
    )
    op.create_check_constraint(
        "ck_articulos_conocimiento_ayuda",
        TABLE,
        "(tipo = 'AYUDA') = (ayuda_tema IS NOT NULL) AND "
        "num_nonnulls(ayuda_clave, ayuda_audiencia) = (tipo = 'AYUDA')::int",
    )
    op.create_check_constraint(
        "ck_articulos_conocimiento_ayuda_audiencia",
        TABLE,
        "ayuda_audiencia IN "
        "('TODOS', 'SOLICITANTE', 'PERSONAL', 'TECNICO', 'SUPERVISION', 'ADMINISTRADOR')",
    )
    op.create_unique_constraint(
        "uq_articulos_conocimiento_ayuda_clave", TABLE, ["ayuda_tema", "ayuda_clave"]
    )


def downgrade():
    # La versión anterior no conoce estos textos: se pierden y vuelve la ayuda de fábrica.
    op.execute(
        f"DELETE FROM {VERSIONS} WHERE articulo_id IN (SELECT id FROM {TABLE} WHERE tipo = 'AYUDA')"
    )
    op.execute(f"DELETE FROM {TABLE} WHERE tipo = 'AYUDA'")
    op.drop_constraint("uq_articulos_conocimiento_ayuda_clave", TABLE, type_="unique")
    op.drop_constraint("ck_articulos_conocimiento_ayuda_audiencia", TABLE, type_="check")
    op.drop_constraint("ck_articulos_conocimiento_ayuda", TABLE, type_="check")
    op.drop_constraint("ck_articulos_conocimiento_tipo", TABLE, type_="check")
    op.create_check_constraint(
        "ck_articulos_conocimiento_tipo", TABLE, "tipo IN ('ARTICULO', 'GUIA', 'RUNBOOK')"
    )
    for column in ("ayuda_audiencia", "ayuda_clave", "ayuda_tema"):
        op.drop_column(TABLE, column)
