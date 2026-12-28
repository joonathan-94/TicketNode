"""create automations and recurring tasks

Las reglas de cada proyecto con lo que hicieron, y las tareas que se repiten (`v2.3.0`, entrega 6;
docs/06, RN-250 a RN-257).

El historial del proyecto admite que el autor sea el sistema, y una tarea sabe qué recurrente la creó.

Al bajar se pierden las reglas y las tareas que se repiten, aunque las tareas ya creadas se conservan.
Los eventos del sistema se borran: la versión anterior exige una persona en cada uno.

Revision ID: a7d4e1f6b283
Revises: f6c3d9e5a172
Create Date: 2026-12-28 16:00:00.000000

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision = 'a7d4e1f6b283'
down_revision = 'f6c3d9e5a172'
branch_labels = None
depends_on = None

_CATEGORIES = "'SIN_EMPEZAR', 'POR_HACER', 'EN_CURSO', 'HECHA', 'CANCELADA'"


def _of_project(table, column, target, name):
    return sa.ForeignKeyConstraint(
        ['proyecto_id', column], [f'{target}.proyecto_id', f'{target}.id'],
        name=f'fk_{table}_{name}', ondelete='RESTRICT',
    )


def _authorship():
    return [
        sa.Column('fecha_creacion', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('usuario_creacion_id', sa.BigInteger(), nullable=False),
        sa.Column('fecha_modificacion', sa.DateTime(timezone=True), nullable=True),
        sa.Column('usuario_modificacion_id', sa.BigInteger(), nullable=True),
        sa.Column('version', sa.Integer(), server_default='1', nullable=False),
        sa.ForeignKeyConstraint(['proyecto_id'], ['proyectos.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['usuario_creacion_id'], ['usuarios.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['usuario_modificacion_id'], ['usuarios.id'], ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id'),
    ]


def upgrade():
    _create_rules()
    _create_recurring()

    op.add_column('tareas', sa.Column('recurrente_id', sa.BigInteger(), nullable=True))
    op.add_column('tareas', sa.Column('fecha_ocurrencia', sa.Date(), nullable=True))
    op.create_foreign_key(
        'fk_tareas_recurrente_del_proyecto',
        'tareas',
        'tareas_recurrentes',
        ['proyecto_id', 'recurrente_id'],
        ['proyecto_id', 'id'],
        ondelete='RESTRICT',
    )
    op.create_check_constraint(
        'ck_tareas_ocurrencia',
        'tareas',
        '(recurrente_id IS NULL) = (fecha_ocurrencia IS NULL) '
        'AND (recurrente_id IS NULL OR proyecto_id IS NOT NULL)',
    )
    op.create_index(
        'uq_tareas_ocurrencia',
        'tareas',
        ['recurrente_id', 'fecha_ocurrencia'],
        unique=True,
        postgresql_where=sa.text('recurrente_id IS NOT NULL'),
    )

    op.add_column(
        'historial_proyecto',
        sa.Column('actor_tipo', sa.String(length=20), server_default='USUARIO', nullable=False),
    )
    op.alter_column('historial_proyecto', 'actor_usuario_id', existing_type=sa.BigInteger(), nullable=True)
    op.create_check_constraint(
        'ck_historial_proyecto_actor_coherente',
        'historial_proyecto',
        "(actor_tipo = 'SISTEMA' AND actor_usuario_id IS NULL) "
        "OR (actor_tipo = 'USUARIO' AND actor_usuario_id IS NOT NULL)",
    )


def _create_rules():
    op.create_table(
        'automatizaciones',
        sa.Column('id', sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column('proyecto_id', sa.BigInteger(), nullable=False),
        sa.Column('nombre', sa.String(length=80), nullable=False),
        sa.Column('evento', sa.String(length=20), nullable=False),
        sa.Column('categoria', sa.String(length=20), nullable=True),
        sa.Column('condicion_tipo_id', sa.BigInteger(), nullable=True),
        sa.Column('condicion_prioridad_id', sa.BigInteger(), nullable=True),
        sa.Column('condicion_etiqueta_id', sa.BigInteger(), nullable=True),
        sa.Column('condicion_campo_id', sa.BigInteger(), nullable=True),
        sa.Column('condicion_opcion_id', sa.BigInteger(), nullable=True),
        sa.Column('condicion_persona_id', sa.BigInteger(), nullable=True),
        sa.Column('accion_etiqueta_id', sa.BigInteger(), nullable=True),
        sa.Column('accion_sprint', sa.String(length=20), nullable=True),
        sa.Column('accion_responsable_id', sa.BigInteger(), nullable=True),
        sa.Column('accion_estado_id', sa.BigInteger(), nullable=True),
        sa.Column('accion_aviso', sa.String(length=20), nullable=True),
        sa.Column('encendida', sa.Boolean(), server_default=sa.text('false'), nullable=False),
        sa.Column('encendida_desde', sa.Date(), nullable=True),
        sa.Column('activo', sa.Boolean(), server_default=sa.text('true'), nullable=False),
        *_authorship(),
        sa.CheckConstraint("nombre ~ '\\S'", name='ck_automatizaciones_nombre_no_vacio'),
        sa.CheckConstraint(
            "evento IN ('CATEGORIA', 'ASIGNADA', 'VENCIDA', 'DESDE_TICKET')",
            name='ck_automatizaciones_evento',
        ),
        sa.CheckConstraint(
            "(evento = 'CATEGORIA') = (categoria IS NOT NULL) "
            f"AND (categoria IN ({_CATEGORIES}))",
            name='ck_automatizaciones_categoria',
        ),
        sa.CheckConstraint(
            'num_nonnulls(condicion_opcion_id, condicion_persona_id) <= '
            'num_nonnulls(condicion_campo_id)',
            name='ck_automatizaciones_condicion_campo',
        ),
        sa.CheckConstraint(
            "accion_sprint IN ('EN_CURSO', 'PROXIMO')", name='ck_automatizaciones_sprint'
        ),
        sa.CheckConstraint(
            "accion_aviso IN ('RESPONSABLES', 'SEGUIDORES', 'GESTION')",
            name='ck_automatizaciones_aviso',
        ),
        sa.CheckConstraint(
            'num_nonnulls(accion_etiqueta_id, accion_sprint, accion_responsable_id, '
            'accion_estado_id, accion_aviso) >= 1',
            name='ck_automatizaciones_alguna_accion',
        ),
        sa.CheckConstraint(
            'encendida = (encendida_desde IS NOT NULL) AND (activo OR NOT encendida)',
            name='ck_automatizaciones_encendida',
        ),
        sa.CheckConstraint('version >= 1', name='ck_automatizaciones_version_gte_1'),
        _of_project('automatizaciones', 'condicion_etiqueta_id', 'etiquetas', 'condicion_etiqueta'),
        _of_project('automatizaciones', 'condicion_campo_id', 'campos_personalizados', 'condicion_campo'),
        sa.ForeignKeyConstraint(
            ['condicion_campo_id', 'condicion_opcion_id'],
            ['opciones_campo.campo_id', 'opciones_campo.id'],
            name='fk_automatizaciones_condicion_opcion',
            ondelete='RESTRICT',
        ),
        _of_project('automatizaciones', 'accion_etiqueta_id', 'etiquetas', 'accion_etiqueta'),
        _of_project('automatizaciones', 'accion_estado_id', 'estados_tarea_proyecto', 'accion_estado'),
        sa.ForeignKeyConstraint(['condicion_tipo_id'], ['tipos_tarea.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['condicion_prioridad_id'], ['prioridades.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['condicion_persona_id'], ['usuarios.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['accion_responsable_id'], ['usuarios.id'], ondelete='RESTRICT'),
        sa.UniqueConstraint('proyecto_id', 'id', name='uq_automatizaciones_proyecto_id_id'),
    )
    op.create_index(
        'uq_automatizaciones_nombre_lower',
        'automatizaciones',
        ['proyecto_id', sa.literal_column('lower(nombre)')],
        unique=True,
        postgresql_where=sa.text('activo'),
    )
    op.create_index(
        'ix_automatizaciones_encendidas',
        'automatizaciones',
        ['proyecto_id', 'evento'],
        unique=False,
        postgresql_where=sa.text('encendida'),
    )

    table = 'ejecuciones_automatizacion'
    op.create_table(
        table,
        sa.Column('id', sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column('proyecto_id', sa.BigInteger(), nullable=False),
        sa.Column('automatizacion_id', sa.BigInteger(), nullable=False),
        sa.Column('tarea_id', sa.BigInteger(), nullable=False),
        sa.Column('fecha_hora', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('usuario_id', sa.BigInteger(), nullable=True),
        sa.Column('fecha_vencida', sa.Date(), nullable=True),
        sa.Column('hecho', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('omitido', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        _of_project(table, 'automatizacion_id', 'automatizaciones', 'regla_del_proyecto'),
        _of_project(table, 'tarea_id', 'tareas', 'tarea_del_proyecto'),
        sa.ForeignKeyConstraint(['usuario_id'], ['usuarios.id'], ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_ejecuciones_automatizacion_regla', table, ['automatizacion_id', 'id'], unique=False)
    op.create_index('ix_ejecuciones_automatizacion_tarea_id', table, ['tarea_id'], unique=False)
    op.create_index(
        'uq_ejecuciones_automatizacion_vencida',
        table,
        ['automatizacion_id', 'tarea_id', 'fecha_vencida'],
        unique=True,
        postgresql_where=sa.text('fecha_vencida IS NOT NULL'),
    )


def _create_recurring():
    op.create_table(
        'tareas_recurrentes',
        sa.Column('id', sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column('proyecto_id', sa.BigInteger(), nullable=False),
        sa.Column('titulo', sa.String(length=200), nullable=False),
        sa.Column('descripcion', sa.Text(), nullable=True),
        sa.Column('tipo_id', sa.BigInteger(), nullable=True),
        sa.Column('prioridad_id', sa.BigInteger(), nullable=True),
        sa.Column('plazo', sa.SmallInteger(), server_default='0', nullable=False),
        sa.Column('frecuencia', sa.String(length=20), nullable=False),
        sa.Column('cada', sa.SmallInteger(), server_default='1', nullable=False),
        sa.Column('dias_semana', postgresql.ARRAY(sa.SmallInteger()), nullable=True),
        sa.Column('dia_mes', sa.SmallInteger(), nullable=True),
        sa.Column('fecha_inicio', sa.Date(), nullable=False),
        sa.Column('fecha_fin', sa.Date(), nullable=True),
        sa.Column('proxima_fecha', sa.Date(), nullable=True),
        sa.Column('en_marcha', sa.Boolean(), server_default=sa.text('true'), nullable=False),
        sa.Column('activo', sa.Boolean(), server_default=sa.text('true'), nullable=False),
        *_authorship(),
        sa.CheckConstraint("titulo ~ '\\S'", name='ck_tareas_recurrentes_titulo_no_vacio'),
        sa.CheckConstraint(
            "frecuencia IN ('DIARIA', 'SEMANAL', 'MENSUAL')", name='ck_tareas_recurrentes_frecuencia'
        ),
        sa.CheckConstraint(
            "cada BETWEEN 1 AND 12 AND (frecuencia <> 'DIARIA' OR cada = 1)",
            name='ck_tareas_recurrentes_cada',
        ),
        sa.CheckConstraint(
            "(frecuencia = 'SEMANAL') = (dias_semana IS NOT NULL) "
            'AND cardinality(dias_semana) >= 1 AND dias_semana <@ ARRAY[1,2,3,4,5,6,7]::smallint[]',
            name='ck_tareas_recurrentes_dias_semana',
        ),
        sa.CheckConstraint(
            "(frecuencia = 'MENSUAL') = (dia_mes IS NOT NULL) AND dia_mes BETWEEN 1 AND 31",
            name='ck_tareas_recurrentes_dia_mes',
        ),
        sa.CheckConstraint('plazo BETWEEN 0 AND 60', name='ck_tareas_recurrentes_plazo'),
        sa.CheckConstraint(
            'fecha_fin IS NULL OR fecha_fin >= fecha_inicio', name='ck_tareas_recurrentes_fechas'
        ),
        sa.CheckConstraint('activo OR NOT en_marcha', name='ck_tareas_recurrentes_en_marcha'),
        sa.CheckConstraint('version >= 1', name='ck_tareas_recurrentes_version_gte_1'),
        sa.ForeignKeyConstraint(['tipo_id'], ['tipos_tarea.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['prioridad_id'], ['prioridades.id'], ondelete='RESTRICT'),
        sa.UniqueConstraint('proyecto_id', 'id', name='uq_tareas_recurrentes_proyecto_id_id'),
    )
    op.create_index(
        'ix_tareas_recurrentes_proxima_fecha',
        'tareas_recurrentes',
        ['proxima_fecha'],
        unique=False,
        postgresql_where=sa.text('en_marcha'),
    )
    op.create_table(
        'tareas_recurrentes_responsables',
        sa.Column('recurrente_id', sa.BigInteger(), nullable=False),
        sa.Column('usuario_id', sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(['recurrente_id'], ['tareas_recurrentes.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['usuario_id'], ['usuarios.id'], ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('recurrente_id', 'usuario_id'),
    )
    op.create_index(
        op.f('ix_tareas_recurrentes_responsables_usuario_id'),
        'tareas_recurrentes_responsables',
        ['usuario_id'],
        unique=False,
    )
    op.create_table(
        'tareas_recurrentes_etiquetas',
        sa.Column('recurrente_id', sa.BigInteger(), nullable=False),
        sa.Column('etiqueta_id', sa.BigInteger(), nullable=False),
        sa.Column('proyecto_id', sa.BigInteger(), nullable=False),
        _of_project('tareas_recurrentes_etiquetas', 'recurrente_id', 'tareas_recurrentes', 'recurrente'),
        _of_project('tareas_recurrentes_etiquetas', 'etiqueta_id', 'etiquetas', 'etiqueta'),
        sa.PrimaryKeyConstraint('recurrente_id', 'etiqueta_id'),
    )
    op.create_index(
        'ix_tareas_recurrentes_etiquetas_etiqueta_id',
        'tareas_recurrentes_etiquetas',
        ['etiqueta_id'],
        unique=False,
    )


def downgrade():
    op.execute(
        "DELETE FROM historial_proyecto WHERE actor_tipo = 'SISTEMA' "
        "OR tipo_evento LIKE 'RECURRENTE\\_%' OR tipo_evento = 'PROYECTO_REGLAS_MODIFICADAS'"
    )
    op.execute("DELETE FROM notificaciones WHERE tipo_evento = 'AVISO_DE_REGLA'")
    op.drop_constraint('ck_historial_proyecto_actor_coherente', 'historial_proyecto', type_='check')
    op.alter_column('historial_proyecto', 'actor_usuario_id', existing_type=sa.BigInteger(), nullable=False)
    op.drop_column('historial_proyecto', 'actor_tipo')

    op.drop_index('uq_tareas_ocurrencia', table_name='tareas')
    op.drop_constraint('ck_tareas_ocurrencia', 'tareas', type_='check')
    op.drop_constraint('fk_tareas_recurrente_del_proyecto', 'tareas', type_='foreignkey')
    op.drop_column('tareas', 'fecha_ocurrencia')
    op.drop_column('tareas', 'recurrente_id')

    op.drop_table('tareas_recurrentes_etiquetas')
    op.drop_table('tareas_recurrentes_responsables')
    op.drop_table('tareas_recurrentes')
    op.drop_table('ejecuciones_automatizacion')
    op.drop_table('automatizaciones')
