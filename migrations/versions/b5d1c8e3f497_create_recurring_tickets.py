"""create recurring tickets

Revision ID: b5d1c8e3f497
Revises: f4c9a2b7d385
Create Date: 2026-12-31 00:00:00.000000

"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "b5d1c8e3f497"
down_revision = "f4c9a2b7d385"
branch_labels = None
depends_on = None


def _key(name, table, *, nullable=False):
    return (
        sa.Column(name, sa.BigInteger(), nullable=nullable),
        sa.ForeignKeyConstraint([name], [f"{table}.id"], ondelete="RESTRICT"),
    )


def upgrade():
    op.create_table(
        "tickets_recurrentes",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("titulo", sa.String(200), nullable=False),
        sa.Column("descripcion", sa.Text(), nullable=False),
        *_key("categoria_id", "categorias"),
        *_key("prioridad_id", "prioridades"),
        *_key("ubicacion_id", "ubicaciones", nullable=True),
        *_key("grupo_id", "grupos", nullable=True),
        sa.Column("frecuencia", sa.String(20), nullable=False),
        sa.Column("cada", sa.SmallInteger(), server_default="1", nullable=False),
        sa.Column("dias_semana", postgresql.ARRAY(sa.SmallInteger()), nullable=True),
        sa.Column("dia_mes", sa.SmallInteger(), nullable=True),
        sa.Column("fecha_inicio", sa.Date(), nullable=False),
        sa.Column("fecha_fin", sa.Date(), nullable=True),
        sa.Column("proxima_fecha", sa.Date(), nullable=True),
        sa.Column("en_marcha", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("activo", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column(
            "fecha_creacion",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        *_key("usuario_creacion_id", "usuarios"),
        sa.Column("fecha_modificacion", sa.DateTime(timezone=True), nullable=True),
        *_key("usuario_modificacion_id", "usuarios", nullable=True),
        sa.CheckConstraint("titulo ~ '\\S'", name="ck_tickets_recurrentes_titulo_no_vacio"),
        sa.CheckConstraint(
            "frecuencia IN ('DIARIA', 'SEMANAL', 'MENSUAL')",
            name="ck_tickets_recurrentes_frecuencia",
        ),
        sa.CheckConstraint(
            "cada BETWEEN 1 AND 12 AND (frecuencia <> 'DIARIA' OR cada = 1)",
            name="ck_tickets_recurrentes_cada",
        ),
        sa.CheckConstraint(
            "(frecuencia = 'SEMANAL') = (dias_semana IS NOT NULL) "
            "AND cardinality(dias_semana) >= 1 AND dias_semana <@ ARRAY[1,2,3,4,5,6,7]::smallint[]",
            name="ck_tickets_recurrentes_dias_semana",
        ),
        sa.CheckConstraint(
            "(frecuencia = 'MENSUAL') = (dia_mes IS NOT NULL) AND dia_mes BETWEEN 1 AND 31",
            name="ck_tickets_recurrentes_dia_mes",
        ),
        sa.CheckConstraint(
            "fecha_fin IS NULL OR fecha_fin >= fecha_inicio", name="ck_tickets_recurrentes_fechas"
        ),
        sa.CheckConstraint("activo OR NOT en_marcha", name="ck_tickets_recurrentes_en_marcha"),
    )
    op.create_index(
        "ix_tickets_recurrentes_proxima_fecha",
        "tickets_recurrentes",
        ["proxima_fecha"],
        postgresql_where=sa.text("en_marcha"),
    )
    op.add_column("tickets", sa.Column("recurrente_id", sa.BigInteger(), nullable=True))
    op.add_column("tickets", sa.Column("fecha_ocurrencia", sa.Date(), nullable=True))
    op.create_foreign_key(
        "fk_tickets_recurrente_id",
        "tickets",
        "tickets_recurrentes",
        ["recurrente_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_index(
        "uq_tickets_recurrente_ocurrencia",
        "tickets",
        ["recurrente_id", "fecha_ocurrencia"],
        unique=True,
        postgresql_where=sa.text("recurrente_id IS NOT NULL"),
    )


def downgrade():
    op.drop_index("uq_tickets_recurrente_ocurrencia", table_name="tickets")
    op.drop_constraint("fk_tickets_recurrente_id", "tickets", type_="foreignkey")
    op.drop_column("tickets", "fecha_ocurrencia")
    op.drop_column("tickets", "recurrente_id")
    op.drop_table("tickets_recurrentes")
