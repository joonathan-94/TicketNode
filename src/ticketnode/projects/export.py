"""La exportación de los proyectos y de las tareas de uno (RF-099 a RF-101; docs/06, RN-238).

Las filas salen de las mismas consultas que las pantallas: la portada y las vistas de tareas, con su
visibilidad y sus filtros. Se leen por tramos de `CHUNK`: el número de consultas crece con los tramos
y no con las filas.
"""

from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from itertools import batched

from sqlalchemy import func
from sqlalchemy.orm import joinedload, selectinload

from ..exports import Mark, Table
from ..extensions import db
from ..formatting import local_day
from ..models import FieldType, ProjectHealth, Proyecto, Tarea
from ..tasks.custom import CUSTOM_OPTIONS, shown_custom, value_of_field
from ..tasks.progress import ProjectProgress, progress_of, project_progress
from ..tasks.queries import ROW_OPTIONS
from ..tasks.views import TaskFilters, matching_tasks
from ..tasks.workdays import Workdays
from .base import full_name
from .fields import active_fields
from .health import health_of
from .queries import ProjectFilters, projects_statement
from .status_updates import latest_updates

CHUNK = 500


# --- Los proyectos ---------------------------------------------------------------------------

PROJECT_HEADERS = (
    "Número",
    "Nombre",
    "Estado",
    "Salud calculada",
    "Salud publicada",
    "Publicada el",
    "Avance (%)",
    "Tareas hechas",
    "Tareas",
    "Tareas vencidas",
    "Forma de trabajo",
    "Tipo",
    "Prioridad",
    "Quién lo ve",
    "Grupo",
    "Responsables",
    "Inicio previsto",
    "Término previsto",
    "Empezó",
    "Terminó",
)


PROJECT_NOTES = (
    ("Salud calculada", "La que TicketNode deduce de las fechas de las tareas."),
    ("Salud publicada", "La última que contó quien gestiona el proyecto; puede ser distinta."),
    ("Avance (%)", "El de sus tareas, según lo que pesa cada una."),
)

HEALTH_MARKS = {
    ProjectHealth.ATRASADO.label: Mark.BAD,
    ProjectHealth.EN_RIESGO.label: Mark.WARN,
    ProjectHealth.EN_PLAZO.label: Mark.GOOD,
}


def count_projects(user, filters: ProjectFilters, *, today: date) -> int:
    return db.session.scalar(
        db.select(func.count()).select_from(
            projects_statement(user, filters, today=today)
            .with_only_columns(Proyecto.id)
            .order_by(None)
            .subquery()
        )
    )


def project_table(user, filters: ProjectFilters, *, today: date) -> Table:
    return Table(
        "Proyectos",
        PROJECT_HEADERS,
        _project_rows(user, filters, today),
        marks={"Salud calculada": HEALTH_MARKS, "Salud publicada": HEALTH_MARKS},
    )


def _project_rows(user, filters: ProjectFilters, today: date) -> Iterator[list]:
    statement = projects_statement(user, filters, today=today).options(
        joinedload(Proyecto.prioridad), joinedload(Proyecto.grupo)
    )
    workdays = Workdays()
    offset = 0

    while projects := list(db.session.scalars(statement.limit(CHUNK).offset(offset))):
        progress = progress_of(projects, workdays)
        health = health_of(projects, progress, today, workdays)
        updates = latest_updates(projects)

        for project in projects:
            yield _project_row(
                project, progress[project.id], health[project.id], updates.get(project.id)
            )

        offset += CHUNK


def _project_row(project: Proyecto, progress: ProjectProgress, health, update) -> list:
    return [
        project.codigo,
        project.nombre,
        project.estado_nombre + (" (archivado)" if project.archivado else ""),
        health.level.label if health.level else None,
        update.nivel.label if update else None,
        local_day(update.fecha_hora) if update else None,
        progress.percent,
        progress.done,
        progress.total,
        # En uno terminado, lo que quedó sin hacer ya no vence.
        None if project.solo_lectura else health.overdue,
        project.metodologia_nombre,
        project.tipo.nombre if project.tipo else None,
        project.prioridad.nombre if project.prioridad else None,
        project.visibilidad_nombre,
        project.grupo.nombre if project.grupo else None,
        ", ".join(full_name(m.usuario) for m in project.miembros_vigentes if m.es_responsable),
        project.fecha_inicio,
        project.fecha_fin,
        project.fecha_inicio_real,
        project.fecha_fin_real,
    ]


# --- Las tareas de un proyecto ---------------------------------------------------------------


def exported_tasks(
    project: Proyecto, filters: TaskFilters, *, today: date
) -> tuple[list[int], ProjectProgress]:
    """Los ids de las tareas que cumplen los filtros, en el orden de la Lista, y el avance. A
    diferencia de la Lista, no salen las que solo contienen a otras: cada fila dice dentro de cuál
    está."""
    progress = project_progress(project)
    matching = matching_tasks(project, filters, today)

    return [
        node.id for node in progress.in_order() if matching is None or node.id in matching
    ], progress


def task_table(project: Proyecto, ids: list[int], progress: ProjectProgress) -> Table:
    fields = active_fields(project)
    headers = [
        "Número",
        "Título",
        "Dentro de",
        "Nivel",
        "Tipo",
        "Estado",
        "Avance (%)",
        "Responsables",
        "Prioridad",
        "Inicio previsto",
        "Término previsto",
        "Terminada el",
        f"Estimación ({project.unidad_estimacion})",
        "Bloqueada por",
    ]

    if project.usa_sprints:
        headers.append("Sprint")

    if project.usa_versiones:
        headers.append("Versión")

    headers += ["Etiquetas", *(field.nombre for field in fields)]

    return Table("Tareas", headers, _task_rows(project, ids, progress, fields))


def _task_rows(project: Proyecto, ids, progress: ProjectProgress, fields) -> Iterator[list]:
    options = [*ROW_OPTIONS, *CUSTOM_OPTIONS, joinedload(Tarea.prioridad), joinedload(Tarea.padre)]

    if project.usa_sprints:
        options.append(selectinload(Tarea.sprint))

    if project.usa_versiones:
        options.append(joinedload(Tarea.version_proyecto))

    for chunk in batched(ids, CHUNK, strict=False):
        tasks = {
            task.id: task
            for task in db.session.scalars(
                db.select(Tarea).where(Tarea.id.in_(chunk)).options(*options)
            )
        }

        for task_id in chunk:
            yield _task_row(project, tasks[task_id], progress, fields)


def _task_row(project: Proyecto, task: Tarea, progress: ProjectProgress, fields) -> list:
    row = [
        task.codigo,
        task.titulo,
        f"{task.padre.codigo} {task.padre.titulo}" if task.padre else None,
        task.nivel,
        task.tipo.nombre if task.tipo else None,
        task.estado.nombre,
        # Un hito se cumple o no: no tiene avance.
        None if task.es_hito else progress.percent_of(task.id),
        ", ".join(full_name(item.usuario) for item in task.responsables_vigentes),
        task.prioridad.nombre if task.prioridad else None,
        task.fecha_inicio,
        task.fecha_fin,
        task.fecha_fin_real,
        _number(task.estimacion),
        task.motivo_bloqueo,
    ]

    if project.usa_sprints:
        row.append(task.sprint.nombre if task.sprint else None)

    if project.usa_versiones:
        row.append(task.version_proyecto.nombre if task.version_proyecto else None)

    return [
        *row,
        ", ".join(label.nombre for label in task.etiquetas),
        *(_custom_value(task, field) for field in fields),
    ]


def _custom_value(task: Tarea, field):
    """Los números y las fechas, como tales: en la hoja de cálculo se suman y se ordenan."""
    if field.tipo == FieldType.NUMERO:
        return _number(value_of_field(task, field))

    return value_of_field(task, field) if field.tipo == FieldType.FECHA else shown_custom(task, field)


def _number(value: Decimal | None) -> int | float | None:
    if value is None:
        return None

    return int(value) if value == value.to_integral_value() else float(value)
