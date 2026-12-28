"""create project documents and raid

Las páginas de un proyecto con todas sus versiones, y su registro de riesgos, supuestos, problemas y
decisiones (`v2.3.0`, entrega 5; docs/06, RN-243 a RN-249).

El historial del proyecto gana `raid_id`: de qué elemento del registro habla un evento.

Al bajar se pierden los documentos y el registro; los eventos que los contaban se borran con ellos,
porque la versión anterior no sabría mostrarlos.

Revision ID: f6c3d9e5a172
Revises: e5b2c8d4f069
Create Date: 2026-12-28 10:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'f6c3d9e5a172'
down_revision = 'e5b2c8d4f069'
branch_labels = None
depends_on = None

_TYPES = "tipo IN ('ACTA', 'ESPECIFICACION', 'MANUAL', 'OTRO')"
_CONTENT = "contenido ~ '\\S' AND char_length(contenido) <= 20000"


def upgrade():
    op.create_table(
        'documentos_proyecto',
        sa.Column('id', sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column('proyecto_id', sa.BigInteger(), nullable=False),
        sa.Column('numero', sa.Integer(), nullable=False),
        sa.Column('tipo', sa.String(length=20), nullable=False),
        sa.Column('titulo', sa.String(length=200), nullable=False),
        sa.Column('contenido', sa.Text(), nullable=False),
        sa.Column('activo', sa.Boolean(), server_default=sa.text('true'), nullable=False),
        sa.Column('fecha_creacion', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('usuario_creacion_id', sa.BigInteger(), nullable=False),
        sa.Column('fecha_modificacion', sa.DateTime(timezone=True), nullable=True),
        sa.Column('usuario_modificacion_id', sa.BigInteger(), nullable=True),
        sa.Column('version', sa.Integer(), server_default='1', nullable=False),
        sa.CheckConstraint(_TYPES, name='ck_documentos_proyecto_tipo'),
        sa.CheckConstraint('numero >= 1', name='ck_documentos_proyecto_numero'),
        sa.CheckConstraint("titulo ~ '\\S'", name='ck_documentos_proyecto_titulo_no_vacio'),
        sa.CheckConstraint(_CONTENT, name='ck_documentos_proyecto_contenido'),
        sa.CheckConstraint('version >= 1', name='ck_documentos_proyecto_version_gte_1'),
        sa.ForeignKeyConstraint(['proyecto_id'], ['proyectos.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['usuario_creacion_id'], ['usuarios.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['usuario_modificacion_id'], ['usuarios.id'], ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('proyecto_id', 'numero', name='uq_documentos_proyecto_numero'),
    )
    op.create_table(
        'documentos_proyecto_versiones',
        sa.Column('documento_id', sa.BigInteger(), nullable=False),
        sa.Column('numero', sa.Integer(), nullable=False),
        sa.Column('tipo', sa.String(length=20), nullable=False),
        sa.Column('titulo', sa.String(length=200), nullable=False),
        sa.Column('contenido', sa.Text(), nullable=False),
        sa.Column('fecha_hora', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('usuario_id', sa.BigInteger(), nullable=False),
        sa.CheckConstraint(_TYPES, name='ck_documentos_versiones_tipo'),
        sa.CheckConstraint('numero >= 1', name='ck_documentos_versiones_numero'),
        sa.CheckConstraint(_CONTENT, name='ck_documentos_versiones_contenido'),
        sa.ForeignKeyConstraint(['documento_id'], ['documentos_proyecto.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['usuario_id'], ['usuarios.id'], ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('documento_id', 'numero'),
    )
    op.create_table(
        'registro_raid',
        sa.Column('id', sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column('proyecto_id', sa.BigInteger(), nullable=False),
        sa.Column('numero', sa.Integer(), nullable=False),
        sa.Column('tipo', sa.String(length=20), nullable=False),
        sa.Column('titulo', sa.String(length=200), nullable=False),
        sa.Column('detalle', sa.Text(), nullable=True),
        sa.Column('probabilidad', sa.SmallInteger(), nullable=True),
        sa.Column('impacto', sa.SmallInteger(), nullable=True),
        sa.Column('respuesta', sa.Text(), nullable=True),
        sa.Column('responsable_id', sa.BigInteger(), nullable=True),
        sa.Column('fecha_revision', sa.Date(), nullable=True),
        sa.Column('revision_avisada', sa.Date(), nullable=True),
        sa.Column('estado', sa.String(length=20), server_default='ABIERTO', nullable=False),
        sa.Column('resultado', sa.Text(), nullable=True),
        sa.Column('fecha_cierre', sa.DateTime(timezone=True), nullable=True),
        sa.Column('cerrado_por_usuario_id', sa.BigInteger(), nullable=True),
        sa.Column('fecha_creacion', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('usuario_creacion_id', sa.BigInteger(), nullable=False),
        sa.Column('fecha_modificacion', sa.DateTime(timezone=True), nullable=True),
        sa.Column('usuario_modificacion_id', sa.BigInteger(), nullable=True),
        sa.Column('version', sa.Integer(), server_default='1', nullable=False),
        sa.CheckConstraint(
            "(tipo = 'RIESGO' AND estado IN ('ABIERTO', 'OCURRIDO', 'DESCARTADO')) "
            "OR (tipo = 'SUPUESTO' AND estado IN ('ABIERTO', 'CONFIRMADO', 'DESCARTADO')) "
            "OR (tipo = 'PROBLEMA' AND estado IN ('ABIERTO', 'RESUELTO', 'DESCARTADO')) "
            "OR (tipo = 'DECISION' AND estado IN ('ABIERTO', 'TOMADO', 'DESCARTADO'))",
            name='ck_registro_raid_estado',
        ),
        sa.CheckConstraint('numero >= 1', name='ck_registro_raid_numero'),
        sa.CheckConstraint("titulo ~ '\\S'", name='ck_registro_raid_titulo_no_vacio'),
        sa.CheckConstraint(
            "coalesce(detalle, 'x') ~ '\\S' AND coalesce(respuesta, 'x') ~ '\\S' "
            "AND coalesce(resultado, 'x') ~ '\\S'",
            name='ck_registro_raid_textos_no_vacios',
        ),
        sa.CheckConstraint(
            "(probabilidad IS NOT NULL) = (tipo = 'RIESGO') "
            "AND (impacto IS NOT NULL) = (tipo IN ('RIESGO', 'PROBLEMA')) "
            "AND coalesce(probabilidad, 1) BETWEEN 1 AND 3 AND coalesce(impacto, 1) BETWEEN 1 AND 3",
            name='ck_registro_raid_medidas',
        ),
        sa.CheckConstraint(
            "CASE WHEN estado = 'ABIERTO' "
            "THEN num_nonnulls(fecha_cierre, cerrado_por_usuario_id, resultado) = 0 "
            "ELSE num_nulls(fecha_cierre, cerrado_por_usuario_id) = 0 END",
            name='ck_registro_raid_cierre',
        ),
        sa.CheckConstraint('version >= 1', name='ck_registro_raid_version_gte_1'),
        sa.ForeignKeyConstraint(['proyecto_id'], ['proyectos.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['responsable_id'], ['usuarios.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['cerrado_por_usuario_id'], ['usuarios.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['usuario_creacion_id'], ['usuarios.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['usuario_modificacion_id'], ['usuarios.id'], ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('proyecto_id', 'numero', name='uq_registro_raid_numero'),
        sa.UniqueConstraint('proyecto_id', 'id', name='uq_registro_raid_proyecto_id_id'),
    )
    op.create_index(
        'ix_registro_raid_por_revisar',
        'registro_raid',
        ['fecha_revision'],
        unique=False,
        postgresql_where=sa.text("estado = 'ABIERTO' AND fecha_revision IS NOT NULL"),
    )
    op.create_index(
        'ix_registro_raid_responsable_id', 'registro_raid', ['responsable_id'], unique=False
    )
    op.add_column('historial_proyecto', sa.Column('raid_id', sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        'fk_historial_proyecto_raid_del_proyecto',
        'historial_proyecto',
        'registro_raid',
        ['proyecto_id', 'raid_id'],
        ['proyecto_id', 'id'],
        ondelete='RESTRICT',
    )
    op.create_index(
        'ix_historial_proyecto_raid_fecha',
        'historial_proyecto',
        ['raid_id', 'fecha_hora', 'id'],
        unique=False,
        postgresql_where=sa.text('raid_id IS NOT NULL'),
    )


def downgrade():
    op.execute(
        "DELETE FROM historial_proyecto "
        "WHERE tipo_evento LIKE 'DOCUMENTO\\_%' OR tipo_evento LIKE 'RAID\\_%'"
    )
    op.execute("DELETE FROM notificaciones WHERE tipo_evento LIKE 'RAID\\_%'")
    op.drop_index('ix_historial_proyecto_raid_fecha', table_name='historial_proyecto')
    op.drop_constraint(
        'fk_historial_proyecto_raid_del_proyecto', 'historial_proyecto', type_='foreignkey'
    )
    op.drop_column('historial_proyecto', 'raid_id')
    op.drop_table('registro_raid')
    op.drop_table('documentos_proyecto_versiones')
    op.drop_table('documentos_proyecto')
