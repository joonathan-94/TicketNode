"""create absences

Las ausencias del personal (`v2.3.0`, entrega 1; docs/06, RN-225 a RN-229).

Al bajar se pierden.

Revision ID: c4f8a1d7e936
Revises: b7e2c5a8f164
Create Date: 2026-12-27 21:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'c4f8a1d7e936'
down_revision = 'b7e2c5a8f164'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'ausencias',
        sa.Column('id', sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column('usuario_id', sa.BigInteger(), nullable=False),
        sa.Column('motivo', sa.String(length=20), nullable=False),
        sa.Column('detalle', sa.String(length=300), nullable=True),
        sa.Column('fecha_inicio', sa.Date(), nullable=False),
        sa.Column('fecha_fin', sa.Date(), nullable=False),
        sa.Column('jornada', sa.String(length=10), server_default='COMPLETA', nullable=False),
        sa.Column('version', sa.Integer(), server_default='1', nullable=False),
        sa.Column(
            'fecha_creacion',
            sa.DateTime(timezone=True),
            server_default=sa.text('now()'),
            nullable=False,
        ),
        sa.Column('usuario_creacion_id', sa.BigInteger(), nullable=False),
        sa.Column('fecha_modificacion', sa.DateTime(timezone=True), nullable=True),
        sa.Column('usuario_modificacion_id', sa.BigInteger(), nullable=True),
        sa.Column('fecha_anulacion', sa.DateTime(timezone=True), nullable=True),
        sa.Column('usuario_anulacion_id', sa.BigInteger(), nullable=True),
        sa.CheckConstraint(
            "motivo IN ('VACACIONES', 'LICENCIA', 'PERMISO', 'OTRO')", name='ck_ausencias_motivo'
        ),
        sa.CheckConstraint(
            "jornada IN ('COMPLETA', 'MANANA', 'TARDE')", name='ck_ausencias_jornada'
        ),
        sa.CheckConstraint('fecha_fin >= fecha_inicio', name='ck_ausencias_fin_posterior'),
        sa.CheckConstraint(
            "jornada = 'COMPLETA' OR fecha_inicio = fecha_fin", name='ck_ausencias_medio_dia'
        ),
        sa.CheckConstraint("detalle ~ '\\S'", name='ck_ausencias_detalle_no_vacio'),
        sa.CheckConstraint('version >= 1', name='ck_ausencias_version_gte_1'),
        sa.CheckConstraint(
            'num_nonnulls(fecha_anulacion, usuario_anulacion_id) IN (0, 2)',
            name='ck_ausencias_anulacion_completa',
        ),
        sa.ForeignKeyConstraint(['usuario_id'], ['usuarios.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['usuario_creacion_id'], ['usuarios.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(
            ['usuario_modificacion_id'], ['usuarios.id'], ondelete='RESTRICT'
        ),
        sa.ForeignKeyConstraint(['usuario_anulacion_id'], ['usuarios.id'], ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(
        'ix_ausencias_usuario_id_fecha_fin',
        'ausencias',
        ['usuario_id', 'fecha_fin'],
        unique=False,
        postgresql_where=sa.text('fecha_anulacion IS NULL'),
    )


def downgrade():
    op.drop_table('ausencias')
