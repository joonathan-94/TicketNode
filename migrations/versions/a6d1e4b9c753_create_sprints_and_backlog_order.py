"""create sprints and backlog order

Los sprints de un proyecto, el paso de cada tarea por ellos y el orden del backlog (`v2.2.0`,
entrega 1; docs/06, RN-210 a RN-213).

Las tareas que ya existen quedan en el orden de la Lista. Al bajar se pierden los sprints y el orden.

Revision ID: a6d1e4b9c753
Revises: f2c9b5e8d146
Create Date: 2026-12-27 12:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'a6d1e4b9c753'
down_revision = 'f2c9b5e8d146'
branch_labels = None
depends_on = None

# El hueco entre dos tareas (`tasks/service.py`, BACKLOG_STEP).
STEP = 1024


def upgrade():
    op.create_table(
        'sprints',
        sa.Column('id', sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column('proyecto_id', sa.BigInteger(), nullable=False),
        sa.Column('numero', sa.Integer(), nullable=False),
        sa.Column('nombre', sa.String(length=60), nullable=False),
        sa.Column('objetivo', sa.String(length=500), nullable=True),
        sa.Column('fecha_inicio', sa.Date(), nullable=True),
        sa.Column('fecha_fin', sa.Date(), nullable=True),
        sa.Column('capacidad', sa.Numeric(precision=8, scale=2), nullable=True),
        sa.Column('estado', sa.String(length=20), server_default='PLANIFICADO', nullable=False),
        sa.Column('fecha_iniciado', sa.DateTime(timezone=True), nullable=True),
        sa.Column('iniciado_por_usuario_id', sa.BigInteger(), nullable=True),
        sa.Column('fecha_terminado', sa.DateTime(timezone=True), nullable=True),
        sa.Column('terminado_por_usuario_id', sa.BigInteger(), nullable=True),
        sa.Column('comprometido', sa.Numeric(precision=10, scale=2), nullable=True),
        sa.Column('completado', sa.Numeric(precision=10, scale=2), nullable=True),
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
            "estado IN ('PLANIFICADO', 'ACTIVO', 'CERRADO', 'DESCARTADO')",
            name='ck_sprints_estado',
        ),
        sa.CheckConstraint('numero >= 1', name='ck_sprints_numero'),
        sa.CheckConstraint("nombre ~ '\\S'", name='ck_sprints_nombre_no_vacio'),
        sa.CheckConstraint("objetivo ~ '\\S'", name='ck_sprints_objetivo_no_vacio'),
        sa.CheckConstraint('capacidad > 0', name='ck_sprints_capacidad'),
        sa.CheckConstraint(
            'fecha_fin BETWEEN fecha_inicio AND fecha_inicio + 59', name='ck_sprints_fechas'
        ),
        sa.CheckConstraint('version >= 1', name='ck_sprints_version_gte_1'),
        sa.CheckConstraint(
            "CASE WHEN estado IN ('ACTIVO', 'CERRADO') "
            'THEN num_nulls(fecha_inicio, fecha_fin, fecha_iniciado, iniciado_por_usuario_id, '
            'comprometido) = 0 '
            'ELSE num_nonnulls(fecha_iniciado, iniciado_por_usuario_id, comprometido) = 0 END',
            name='ck_sprints_iniciado',
        ),
        sa.CheckConstraint(
            "CASE WHEN estado IN ('CERRADO', 'DESCARTADO') "
            'THEN num_nulls(fecha_terminado, terminado_por_usuario_id) = 0 '
            'ELSE num_nonnulls(fecha_terminado, terminado_por_usuario_id) = 0 END',
            name='ck_sprints_terminado',
        ),
        sa.CheckConstraint(
            "(estado = 'CERRADO') = (completado IS NOT NULL)", name='ck_sprints_completado'
        ),
        sa.ForeignKeyConstraint(['proyecto_id'], ['proyectos.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(
            ['iniciado_por_usuario_id'], ['usuarios.id'], ondelete='RESTRICT'
        ),
        sa.ForeignKeyConstraint(
            ['terminado_por_usuario_id'], ['usuarios.id'], ondelete='RESTRICT'
        ),
        sa.ForeignKeyConstraint(['usuario_creacion_id'], ['usuarios.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(
            ['usuario_modificacion_id'], ['usuarios.id'], ondelete='RESTRICT'
        ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('proyecto_id', 'numero', name='uq_sprints_proyecto_numero'),
        sa.UniqueConstraint('proyecto_id', 'id', name='uq_sprints_proyecto_id_id'),
    )
    op.create_index(
        'uq_sprints_activo',
        'sprints',
        ['proyecto_id'],
        unique=True,
        postgresql_where=sa.text("estado = 'ACTIVO'"),
    )
    op.create_table(
        'tareas_sprints',
        sa.Column('id', sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column('proyecto_id', sa.BigInteger(), nullable=False),
        sa.Column('sprint_id', sa.BigInteger(), nullable=False),
        sa.Column('tarea_id', sa.BigInteger(), nullable=False),
        sa.Column(
            'fecha_inicio',
            sa.DateTime(timezone=True),
            server_default=sa.text('now()'),
            nullable=False,
        ),
        sa.Column('fecha_fin', sa.DateTime(timezone=True), nullable=True),
        sa.Column('pendiente', sa.Boolean(), server_default=sa.text('false'), nullable=False),
        sa.Column('agregada_por_usuario_id', sa.BigInteger(), nullable=False),
        sa.Column('quitada_por_usuario_id', sa.BigInteger(), nullable=True),
        sa.CheckConstraint(
            'fecha_fin IS NULL OR fecha_fin >= fecha_inicio',
            name='ck_tareas_sprints_fin_posterior',
        ),
        sa.CheckConstraint(
            '(fecha_fin IS NULL) = (quitada_por_usuario_id IS NULL)',
            name='ck_tareas_sprints_fin_con_autor',
        ),
        sa.CheckConstraint(
            'fecha_fin IS NOT NULL OR NOT pendiente', name='ck_tareas_sprints_pendiente'
        ),
        sa.ForeignKeyConstraint(['proyecto_id'], ['proyectos.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(
            ['proyecto_id', 'tarea_id'],
            ['tareas.proyecto_id', 'tareas.id'],
            name='fk_tareas_sprints_tarea',
            ondelete='RESTRICT',
        ),
        sa.ForeignKeyConstraint(
            ['proyecto_id', 'sprint_id'],
            ['sprints.proyecto_id', 'sprints.id'],
            name='fk_tareas_sprints_sprint',
            ondelete='RESTRICT',
        ),
        sa.ForeignKeyConstraint(
            ['agregada_por_usuario_id'], ['usuarios.id'], ondelete='RESTRICT'
        ),
        sa.ForeignKeyConstraint(['quitada_por_usuario_id'], ['usuarios.id'], ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(
        'uq_tareas_sprints_vigente',
        'tareas_sprints',
        ['tarea_id'],
        unique=True,
        postgresql_where=sa.text('fecha_fin IS NULL'),
    )
    op.create_index('ix_tareas_sprints_sprint_id', 'tareas_sprints', ['sprint_id', 'tarea_id'])

    op.add_column('tareas', sa.Column('orden_backlog', sa.BigInteger(), nullable=True))
    op.execute(
        f"""
        UPDATE tareas SET orden_backlog = ordenadas.lugar * {STEP}
        FROM (
            SELECT t.id, row_number() OVER (
                PARTITION BY t.proyecto_id
                ORDER BY coalesce(abuela.posicion, madre.posicion, t.posicion),
                    CASE WHEN abuela.id IS NULL AND madre.id IS NULL THEN 0
                        ELSE CASE WHEN abuela.id IS NULL THEN t.posicion ELSE madre.posicion END
                    END,
                    CASE WHEN abuela.id IS NULL THEN 0 ELSE t.posicion END,
                    t.id
            ) AS lugar
            FROM tareas t
            LEFT JOIN tareas madre ON madre.id = t.tarea_padre_id
            LEFT JOIN tareas abuela ON abuela.id = madre.tarea_padre_id
            WHERE t.proyecto_id IS NOT NULL
        ) AS ordenadas
        WHERE ordenadas.id = tareas.id
        """
    )
    op.create_index('ix_tareas_backlog', 'tareas', ['proyecto_id', 'orden_backlog'])


def downgrade():
    # Antes de esta versión el historial no sabe contar estos eventos. Es de solo añadir para la
    # aplicación, no para una migración que deshace la tabla de la que hablan.
    op.execute(
        "DELETE FROM historial_proyecto "
        "WHERE tipo_evento LIKE 'SPRINT\\_%' OR tipo_evento = 'TAREA_SPRINT_CAMBIADO'"
    )
    op.drop_index('ix_tareas_backlog', table_name='tareas')
    op.drop_column('tareas', 'orden_backlog')
    op.drop_table('tareas_sprints')
    op.drop_table('sprints')
