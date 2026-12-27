"""add calendar layers to users

Lo que cada persona eligió ver en el calendario (`v2.1.0`, entrega 7; docs/06, RN-208). Quien ya
existía queda con lo que se ve al principio: todo, también lo de otras personas.

Revision ID: e1a7d4c9b362
Revises: d8f3b6c1a527
Create Date: 2026-12-26 21:00:00.000000

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision = 'e1a7d4c9b362'
down_revision = 'd8f3b6c1a527'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        'usuarios',
        sa.Column(
            'capas_calendario',
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
    )
    op.create_check_constraint(
        'ck_usuarios_capas_calendario',
        'usuarios',
        "jsonb_typeof(capas_calendario) = 'object'",
    )


def downgrade():
    op.drop_constraint('ck_usuarios_capas_calendario', 'usuarios', type_='check')
    op.drop_column('usuarios', 'capas_calendario')
