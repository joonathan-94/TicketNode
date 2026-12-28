"""create project status updates

Cómo va cada proyecto, contado por quien lo gestiona (`v2.3.0`, entrega 3; docs/06, RN-234 a
RN-236).

A los proyectos en curso la semana les empieza a correr el día en que se aplica: nadie recibe un
recordatorio por el tiempo anterior.

Al bajar se pierden las actualizaciones.

Revision ID: d9a3e6c1b847
Revises: c4f8a1d7e936
Create Date: 2026-12-27 23:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'd9a3e6c1b847'
down_revision = 'c4f8a1d7e936'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'actualizaciones_estado',
        sa.Column('id', sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column('proyecto_id', sa.BigInteger(), nullable=False),
        sa.Column('salud', sa.String(length=20), nullable=False),
        sa.Column('texto', sa.Text(), nullable=False),
        sa.Column('salud_calculada', sa.String(length=20), nullable=True),
        sa.Column('avance', sa.SmallInteger(), nullable=False),
        sa.Column(
            'fecha_hora',
            sa.DateTime(timezone=True),
            server_default=sa.text('now()'),
            nullable=False,
        ),
        sa.Column('usuario_id', sa.BigInteger(), nullable=False),
        sa.CheckConstraint(
            "salud IN ('EN_PLAZO', 'EN_RIESGO', 'ATRASADO')",
            name='ck_actualizaciones_estado_salud',
        ),
        sa.CheckConstraint(
            "salud_calculada IN ('EN_PLAZO', 'EN_RIESGO', 'ATRASADO')",
            name='ck_actualizaciones_estado_calculada',
        ),
        sa.CheckConstraint(
            "texto ~ '\\S' AND char_length(texto) <= 2000",
            name='ck_actualizaciones_estado_texto',
        ),
        sa.CheckConstraint(
            'avance BETWEEN 0 AND 100', name='ck_actualizaciones_estado_avance'
        ),
        sa.ForeignKeyConstraint(['proyecto_id'], ['proyectos.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['usuario_id'], ['usuarios.id'], ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(
        'ix_actualizaciones_estado_proyecto_id',
        'actualizaciones_estado',
        ['proyecto_id', 'id'],
        unique=False,
    )
    op.add_column('proyectos', sa.Column('seguimiento_desde', sa.Date(), nullable=True))
    op.execute("UPDATE proyectos SET seguimiento_desde = CURRENT_DATE WHERE estado = 'EN_CURSO'")


def downgrade():
    op.drop_column('proyectos', 'seguimiento_desde')
    op.drop_table('actualizaciones_estado')
