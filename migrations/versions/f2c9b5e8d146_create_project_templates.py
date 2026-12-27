"""create project templates

Las plantillas de proyecto (`v2.1.0`, entrega 8; docs/06, RN-209).

Revision ID: f2c9b5e8d146
Revises: e1a7d4c9b362
Create Date: 2026-12-27 10:00:00.000000

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision = 'f2c9b5e8d146'
down_revision = 'e1a7d4c9b362'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'plantillas_proyecto',
        sa.Column('id', sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column('nombre', sa.String(length=100), nullable=False),
        sa.Column('descripcion', sa.String(length=300), nullable=True),
        sa.Column('metodologia', sa.String(length=20), nullable=False),
        sa.Column('estructura', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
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
        sa.CheckConstraint("nombre ~ '\\S'", name='ck_plantillas_proyecto_nombre_no_vacio'),
        sa.CheckConstraint(
            "descripcion ~ '\\S'", name='ck_plantillas_proyecto_descripcion_no_vacia'
        ),
        sa.CheckConstraint(
            "metodologia IN ('CLASICO', 'KANBAN', 'SCRUM', 'PERSONAL')",
            name='ck_plantillas_proyecto_metodologia',
        ),
        sa.CheckConstraint(
            "jsonb_typeof(estructura) = 'object'", name='ck_plantillas_proyecto_estructura'
        ),
        sa.CheckConstraint('version >= 1', name='ck_plantillas_proyecto_version_gte_1'),
        sa.ForeignKeyConstraint(['usuario_creacion_id'], ['usuarios.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['usuario_modificacion_id'], ['usuarios.id'], ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(
        'uq_plantillas_proyecto_nombre_lower',
        'plantillas_proyecto',
        [sa.literal_column('lower(nombre)')],
        unique=True,
        postgresql_where=sa.text('activo'),
    )


def downgrade():
    op.drop_table('plantillas_proyecto')
