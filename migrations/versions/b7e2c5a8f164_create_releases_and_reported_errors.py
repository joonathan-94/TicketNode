"""create releases and reported errors

Las versiones de un proyecto, en cuál sale cada tarea y los errores que los tickets le escalan
(`v2.2.0`, entrega 3; docs/06, RN-216 a RN-220).

Ningún proyecto recibe errores hasta que quien lo gestiona lo permita. Al bajar se pierden las
versiones y los errores escalados; las tareas que nacieron de uno se conservan.

Revision ID: b7e2c5a8f164
Revises: a6d1e4b9c753
Create Date: 2026-12-27 18:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'b7e2c5a8f164'
down_revision = 'a6d1e4b9c753'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'versiones',
        sa.Column('id', sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column('proyecto_id', sa.BigInteger(), nullable=False),
        sa.Column('numero', sa.Integer(), nullable=False),
        sa.Column('nombre', sa.String(length=40), nullable=False),
        sa.Column('descripcion', sa.String(length=500), nullable=True),
        sa.Column('fecha_prevista', sa.Date(), nullable=True),
        sa.Column('estado', sa.String(length=20), server_default='PLANIFICADA', nullable=False),
        sa.Column('notas', sa.Text(), nullable=True),
        sa.Column('fecha_terminada', sa.DateTime(timezone=True), nullable=True),
        sa.Column('terminada_por_usuario_id', sa.BigInteger(), nullable=True),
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
        sa.CheckConstraint(
            "estado IN ('PLANIFICADA', 'PUBLICADA', 'DESCARTADA')", name='ck_versiones_estado'
        ),
        sa.CheckConstraint('numero >= 1', name='ck_versiones_numero'),
        sa.CheckConstraint("nombre ~ '\\S'", name='ck_versiones_nombre_no_vacio'),
        sa.CheckConstraint("descripcion ~ '\\S'", name='ck_versiones_descripcion_no_vacia'),
        sa.CheckConstraint("notas ~ '\\S'", name='ck_versiones_notas_no_vacias'),
        sa.CheckConstraint('version >= 1', name='ck_versiones_version_gte_1'),
        sa.CheckConstraint(
            "CASE WHEN estado = 'PLANIFICADA' "
            'THEN num_nonnulls(fecha_terminada, terminada_por_usuario_id) = 0 '
            'ELSE num_nulls(fecha_terminada, terminada_por_usuario_id) = 0 END',
            name='ck_versiones_terminada',
        ),
        sa.CheckConstraint(
            "estado <> 'PUBLICADA' OR notas IS NOT NULL", name='ck_versiones_publicada_con_notas'
        ),
        sa.ForeignKeyConstraint(['proyecto_id'], ['proyectos.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(
            ['terminada_por_usuario_id'], ['usuarios.id'], ondelete='RESTRICT'
        ),
        sa.ForeignKeyConstraint(['usuario_creacion_id'], ['usuarios.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(
            ['usuario_modificacion_id'], ['usuarios.id'], ondelete='RESTRICT'
        ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('proyecto_id', 'numero', name='uq_versiones_proyecto_numero'),
        sa.UniqueConstraint('proyecto_id', 'id', name='uq_versiones_proyecto_id_id'),
    )
    op.create_index(
        'uq_versiones_proyecto_nombre',
        'versiones',
        ['proyecto_id', sa.text('lower(nombre)')],
        unique=True,
        postgresql_where=sa.text("estado <> 'DESCARTADA'"),
    )

    op.add_column('tareas', sa.Column('version_proyecto_id', sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        'fk_tareas_version_del_proyecto',
        'tareas',
        'versiones',
        ['proyecto_id', 'version_proyecto_id'],
        ['proyecto_id', 'id'],
        ondelete='RESTRICT',
    )
    op.create_check_constraint(
        'ck_tareas_version_de_proyecto',
        'tareas',
        'ticket_id IS NULL OR version_proyecto_id IS NULL',
    )
    op.create_index(
        'ix_tareas_version_proyecto_id',
        'tareas',
        ['version_proyecto_id'],
        postgresql_where=sa.text('version_proyecto_id IS NOT NULL'),
    )

    op.add_column(
        'proyectos',
        sa.Column('recibe_errores', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    )
    op.create_table(
        'errores_escalados',
        sa.Column('id', sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column('proyecto_id', sa.BigInteger(), nullable=False),
        sa.Column('ticket_id', sa.BigInteger(), nullable=False),
        sa.Column('titulo', sa.String(length=200), nullable=False),
        sa.Column('descripcion', sa.Text(), nullable=True),
        sa.Column('estado', sa.String(length=20), server_default='PENDIENTE', nullable=False),
        sa.Column('escalado_por_usuario_id', sa.BigInteger(), nullable=False),
        sa.Column(
            'fecha_creacion',
            sa.DateTime(timezone=True),
            server_default=sa.text('now()'),
            nullable=False,
        ),
        sa.Column('tarea_id', sa.BigInteger(), nullable=True),
        sa.Column('motivo_rechazo', sa.Text(), nullable=True),
        sa.Column('revisado_por_usuario_id', sa.BigInteger(), nullable=True),
        sa.Column('fecha_revision', sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "estado IN ('PENDIENTE', 'ACEPTADO', 'RECHAZADO')",
            name='ck_errores_escalados_estado',
        ),
        sa.CheckConstraint("titulo ~ '\\S'", name='ck_errores_escalados_titulo_no_vacio'),
        sa.CheckConstraint("motivo_rechazo ~ '\\S'", name='ck_errores_escalados_motivo_no_vacio'),
        sa.CheckConstraint(
            "CASE WHEN estado = 'PENDIENTE' "
            'THEN num_nonnulls(fecha_revision, revisado_por_usuario_id) = 0 '
            'ELSE num_nulls(fecha_revision, revisado_por_usuario_id) = 0 END',
            name='ck_errores_escalados_revision',
        ),
        sa.CheckConstraint(
            "(estado = 'ACEPTADO') = (tarea_id IS NOT NULL)", name='ck_errores_escalados_tarea'
        ),
        sa.CheckConstraint(
            "(estado = 'RECHAZADO') = (motivo_rechazo IS NOT NULL)",
            name='ck_errores_escalados_motivo',
        ),
        sa.ForeignKeyConstraint(['proyecto_id'], ['proyectos.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['ticket_id'], ['tickets.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(
            ['proyecto_id', 'tarea_id'],
            ['tareas.proyecto_id', 'tareas.id'],
            name='fk_errores_escalados_tarea_del_proyecto',
            ondelete='RESTRICT',
        ),
        sa.ForeignKeyConstraint(
            ['escalado_por_usuario_id'], ['usuarios.id'], ondelete='RESTRICT'
        ),
        sa.ForeignKeyConstraint(
            ['revisado_por_usuario_id'], ['usuarios.id'], ondelete='RESTRICT'
        ),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(
        'uq_errores_escalados_pendiente',
        'errores_escalados',
        ['proyecto_id', 'ticket_id'],
        unique=True,
        postgresql_where=sa.text("estado = 'PENDIENTE'"),
    )
    op.create_index(
        'ix_errores_escalados_proyecto', 'errores_escalados', ['proyecto_id', 'estado', 'id']
    )
    op.create_index('ix_errores_escalados_ticket_id', 'errores_escalados', ['ticket_id'])

    op.add_column('notificaciones', sa.Column('proyecto_id', sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        'notificaciones_proyecto_id_fkey',
        'notificaciones',
        'proyectos',
        ['proyecto_id'],
        ['id'],
        ondelete='RESTRICT',
    )


def downgrade():
    # Antes de esta versión nadie sabe contar estos eventos ni abrir estos avisos. El historial es
    # de solo añadir para la aplicación, no para una migración que deshace aquello de lo que habla.
    op.execute(
        "DELETE FROM historial_proyecto "
        "WHERE tipo_evento LIKE 'VERSION\\_%' OR tipo_evento LIKE 'ERROR\\_%' "
        "OR tipo_evento = 'TAREA_VERSION_CAMBIADA'"
    )
    op.execute("DELETE FROM historial_ticket WHERE tipo_evento LIKE 'ERROR\\_%'")
    op.execute(
        "DELETE FROM notificaciones "
        "WHERE tipo_evento IN ('ERROR_RECIBIDO', 'ERROR_REVISADO', 'VERSION_PUBLICADA')"
    )
    op.drop_column('notificaciones', 'proyecto_id')
    op.drop_table('errores_escalados')
    op.drop_column('proyectos', 'recibe_errores')
    op.drop_index('ix_tareas_version_proyecto_id', table_name='tareas')
    op.drop_constraint('ck_tareas_version_de_proyecto', 'tareas', type_='check')
    op.drop_constraint('fk_tareas_version_del_proyecto', 'tareas', type_='foreignkey')
    op.drop_column('tareas', 'version_proyecto_id')
    op.drop_table('versiones')
