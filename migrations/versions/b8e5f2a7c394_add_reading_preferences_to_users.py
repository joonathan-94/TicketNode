"""add reading preferences to users

El tamaño del texto y el contraste que elige cada persona (docs/06, RN-264). Quien ya existía queda
con los normales, así que nada cambia hasta que elija otra cosa.

Revision ID: b8e5f2a7c394
Revises: a7d4e1f6b283
Create Date: 2026-12-31 20:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'b8e5f2a7c394'
down_revision = 'a7d4e1f6b283'
branch_labels = None
depends_on = None


def upgrade():
    for column in ('tamano_texto', 'contraste'):
        op.add_column(
            'usuarios',
            sa.Column(column, sa.String(length=10), server_default='NORMAL', nullable=False),
        )

    op.create_check_constraint(
        'ck_usuarios_tamano_texto',
        'usuarios',
        "tamano_texto IN ('NORMAL', 'GRANDE', 'MUY_GRANDE')",
    )
    op.create_check_constraint(
        'ck_usuarios_contraste',
        'usuarios',
        "contraste IN ('NORMAL', 'ALTO')",
    )


def downgrade():
    op.drop_constraint('ck_usuarios_contraste', 'usuarios', type_='check')
    op.drop_constraint('ck_usuarios_tamano_texto', 'usuarios', type_='check')
    op.drop_column('usuarios', 'contraste')
    op.drop_column('usuarios', 'tamano_texto')
