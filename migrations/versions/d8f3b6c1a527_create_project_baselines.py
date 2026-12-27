"""create project baselines

Las líneas base de un proyecto y las fechas de sus tareas en cada una (`v2.1.0`, entrega 6;
docs/06, RN-207).

Revision ID: d8f3b6c1a527
Revises: c5e9a2d7f418
Create Date: 2026-12-26 22:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'd8f3b6c1a527'
down_revision = 'c5e9a2d7f418'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'lineas_base',
        sa.Column('id', sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column('proyecto_id', sa.BigInteger(), nullable=False),
        sa.Column('numero', sa.SmallInteger(), nullable=False),
        sa.Column('nota', sa.String(length=200), nullable=True),
        sa.Column('fecha_inicio', sa.Date(), nullable=True),
        sa.Column('fecha_fin', sa.Date(), nullable=True),
        sa.Column(
            'fecha_hora',
            sa.DateTime(timezone=True),
            server_default=sa.text('now()'),
            nullable=False,
        ),
        sa.Column('usuario_id', sa.BigInteger(), nullable=False),
        sa.CheckConstraint('numero BETWEEN 1 AND 20', name='ck_lineas_base_numero'),
        sa.CheckConstraint("nota ~ '\\S'", name='ck_lineas_base_nota_no_vacia'),
        sa.ForeignKeyConstraint(['proyecto_id'], ['proyectos.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['usuario_id'], ['usuarios.id'], ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('proyecto_id', 'numero', name='uq_lineas_base_proyecto_numero'),
        sa.UniqueConstraint('proyecto_id', 'id', name='uq_lineas_base_proyecto_id'),
    )
    op.create_table(
        'lineas_base_tareas',
        sa.Column('linea_base_id', sa.BigInteger(), nullable=False),
        sa.Column('tarea_id', sa.BigInteger(), nullable=False),
        sa.Column('proyecto_id', sa.BigInteger(), nullable=False),
        sa.Column('fecha_inicio', sa.Date(), nullable=True),
        sa.Column('fecha_fin', sa.Date(), nullable=True),
        sa.ForeignKeyConstraint(
            ['proyecto_id', 'linea_base_id'],
            ['lineas_base.proyecto_id', 'lineas_base.id'],
            name='fk_lineas_base_tareas_linea_base',
            ondelete='RESTRICT',
        ),
        sa.ForeignKeyConstraint(
            ['proyecto_id', 'tarea_id'],
            ['tareas.proyecto_id', 'tareas.id'],
            name='fk_lineas_base_tareas_tarea',
            ondelete='RESTRICT',
        ),
        sa.PrimaryKeyConstraint('linea_base_id', 'tarea_id'),
    )


def downgrade():
    op.drop_table('lineas_base_tareas')
    op.drop_table('lineas_base')
