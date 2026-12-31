"""add ticket search

La columna de búsqueda de texto completo de `tickets` (EVO-40), que calcula la base de datos.
Agregarla reescribe la tabla.

Sin índice GIN: la búsqueda también admite partes de palabra, así que PostgreSQL recorre la tabla
igual (medido con 20 000 tickets: 57 ms).

Revision ID: e6c9a4d2b713
Revises: d5b8e3f1a692
Create Date: 2026-12-31

"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "e6c9a4d2b713"
down_revision = "d5b8e3f1a692"
branch_labels = None
depends_on = None


# Una copia de `search.indexed_text_sql` como era al escribir esta migración.
def _indexed(column, weight):
    plain = f"translate(lower({column}), 'áàäâéèëêíìïîóòöôúùüûñ', 'aaaaeeeeiiiioooouuuun')"

    return (
        f"setweight(to_tsvector('spanish'::regconfig, {column}), '{weight}') || "
        f"setweight(to_tsvector('simple'::regconfig, {plain}), '{weight}')"
    )


def upgrade():
    expression = " || ".join(
        _indexed(column, weight)
        for column, weight in (
            ("titulo", "A"),
            ("descripcion", "B"),
            ("coalesce(resolucion, '')", "C"),
        )
    )
    op.add_column(
        "tickets",
        sa.Column(
            "vector_busqueda",
            postgresql.TSVECTOR(),
            sa.Computed(expression, persisted=True),
            nullable=False,
        ),
    )


def downgrade():
    op.drop_column("tickets", "vector_busqueda")
