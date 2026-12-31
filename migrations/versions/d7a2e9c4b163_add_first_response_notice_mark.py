"""add first response notice mark

Las respuestas que ya estaban vencidas al actualizar se marcan como avisadas: la primera
pasada no debe llenar la campana con todo lo atrasado (docs/06, RN-286).

Revision ID: d7a2e9c4b163
Revises: c5f8d3b0e926
Create Date: 2026-12-31 00:00:00.000000

"""
import sqlalchemy as sa
from alembic import op

revision = "d7a2e9c4b163"
down_revision = "c5f8d3b0e926"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "tickets_sla_periodos",
        sa.Column("fecha_aviso_respuesta_enviado", sa.DateTime(timezone=True), nullable=True),
    )
    op.execute(
        "UPDATE tickets_sla_periodos SET fecha_aviso_respuesta_enviado = now() "
        "WHERE fecha_fin IS NULL AND fecha_vencimiento_respuesta <= now()"
    )


def downgrade():
    op.drop_column("tickets_sla_periodos", "fecha_aviso_respuesta_enviado")
