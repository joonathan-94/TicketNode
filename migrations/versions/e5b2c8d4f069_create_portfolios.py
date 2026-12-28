"""create portfolios

Los portafolios: varios proyectos que persiguen algo en común (`v2.3.0`, entrega 4; docs/06, RN-239 a
RN-242).

Al bajar se pierden los portafolios, no sus proyectos.

Revision ID: e5b2c8d4f069
Revises: d9a3e6c1b847
Create Date: 2026-12-27 23:30:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'e5b2c8d4f069'
down_revision = 'd9a3e6c1b847'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'portafolios',
        sa.Column('id', sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column('nombre', sa.String(length=100), nullable=False),
        sa.Column('descripcion', sa.String(length=500), nullable=True),
        sa.Column('activo', sa.Boolean(), server_default=sa.text('true'), nullable=False),
        sa.Column(
            'fecha_creacion',
            sa.DateTime(timezone=True),
            server_default=sa.text('now()'),
            nullable=False,
        ),
        sa.Column('usuario_creacion_id', sa.BigInteger(), nullable=False),
        sa.Column('fecha_modificacion', sa.DateTime(timezone=True), nullable=True),
        sa.Column('usuario_modificacion_id', sa.BigInteger(), nullable=True),
        sa.Column('version', sa.Integer(), server_default='1', nullable=False),
        sa.CheckConstraint("nombre ~ '\\S'", name='ck_portafolios_nombre_no_vacio'),
        sa.CheckConstraint("descripcion ~ '\\S'", name='ck_portafolios_descripcion_no_vacia'),
        sa.CheckConstraint('version >= 1', name='ck_portafolios_version_gte_1'),
        sa.ForeignKeyConstraint(['usuario_creacion_id'], ['usuarios.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['usuario_modificacion_id'], ['usuarios.id'], ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(
        'uq_portafolios_nombre_lower',
        'portafolios',
        [sa.text('lower(nombre)')],
        unique=True,
        postgresql_where=sa.text('activo'),
    )
    op.create_table(
        'portafolios_proyectos',
        sa.Column('portafolio_id', sa.BigInteger(), nullable=False),
        sa.Column('proyecto_id', sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(['portafolio_id'], ['portafolios.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['proyecto_id'], ['proyectos.id'], ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('portafolio_id', 'proyecto_id'),
    )
    op.create_index(
        'ix_portafolios_proyectos_proyecto_id',
        'portafolios_proyectos',
        ['proyecto_id'],
        unique=False,
    )


def downgrade():
    op.drop_table('portafolios_proyectos')
    op.drop_table('portafolios')
