"""La salud que TicketNode calcula de un proyecto (EVO-29; docs/06, RN-235).

Solo de los que están en curso. Se mira qué parte de las tareas que quedan ya venció y cuántos días
laborales se corrió el término desde la última línea base; con el término previsto ya pasado, está
atrasado. Los umbrales los cambia el Administrador (`settings.py`).

No se guarda: se calcula al mostrarla, con dos consultas para cualquier cantidad de proyectos.
Siempre dice por qué. No reemplaza a lo que cuenta quien lo gestiona (`status_updates.py`): las dos
se ven juntas.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date

from .. import settings
from ..configuration import value_of
from ..models import ProjectHealth, ProjectState, Proyecto
from ..tasks.progress import ProjectProgress
from ..tasks.workdays import Workdays
from .baselines import days_between_ends, last_day, saved_ends

NO_DATES = "Ninguna tarea tiene fecha de término: no hay con qué calcularla."
NOT_RUNNING = "Se calcula cuando el proyecto está en curso."

_ORDER = list(ProjectHealth)


@dataclass(frozen=True)
class Health:
    # None si no se puede calcular; `reasons` dice por qué.
    level: ProjectHealth | None
    reasons: tuple[str, ...]
    # Las tareas sin terminar y cuántas ya vencieron, sin las que tienen subtareas.
    pending: int
    overdue: int


def health_of(
    projects: Iterable[Proyecto],
    progress: dict[int, ProjectProgress],
    today: date,
    workdays: Workdays | None = None,
) -> dict[int, Health]:
    """La salud de cada proyecto, por id. `progress` es su avance (`progress_of`)."""
    projects = list(projects)
    ends = saved_ends(projects)
    workdays = workdays or Workdays()

    return {
        project.id: _health(project, progress[project.id], ends.get(project.id), today, workdays)
        for project in projects
    }


def project_health(
    project: Proyecto, progress: ProjectProgress, today: date, workdays: Workdays | None = None
) -> Health:
    return health_of([project], {project.id: progress}, today, workdays)[project.id]


def _health(
    project: Proyecto,
    progress: ProjectProgress,
    planned_end: date | None,
    today: date,
    workdays: Workdays,
) -> Health:
    unfinished = progress.unfinished
    pending = len(unfinished)
    overdue = sum(node.end is not None and node.end < today for node in unfinished)

    if project.estado != ProjectState.EN_CURSO or project.archivado:
        return Health(None, (NOT_RUNNING,), pending, overdue)

    end = last_day(progress.nodes)

    if project.fecha_fin is None and end is None:
        return Health(None, (NO_DATES,), pending, overdue)

    found = [
        _by_overdue(pending, overdue),
        _by_drift(days_between_ends(planned_end, end, workdays)),
    ]

    if project.fecha_fin is not None and project.fecha_fin < today:
        found.insert(
            0,
            (ProjectHealth.ATRASADO, f"Debía terminar el {project.fecha_fin.strftime('%d-%m-%Y')}."),
        )

    found = [item for item in found if item is not None]
    level = max((level for level, _reason in found), key=_ORDER.index)

    return Health(level, tuple(reason for _level, reason in found), pending, overdue)


def _by_overdue(pending: int, overdue: int) -> tuple[ProjectHealth, str]:
    if not overdue:
        return ProjectHealth.EN_PLAZO, (
            "Ninguna tarea vencida." if pending else "No quedan tareas sin terminar."
        )

    level = _level(
        # Con enteros: 2 de 20 es exactamente el 10 %.
        overdue * 100,
        value_of(settings.PROJECT_RISK_OVERDUE_PERCENT) * pending,
        value_of(settings.PROJECT_LATE_OVERDUE_PERCENT) * pending,
    )

    if pending == 1:
        return level, "La única tarea sin terminar está vencida."

    verb = "está vencida" if overdue == 1 else "están vencidas"

    return level, f"{overdue} de {pending} tareas sin terminar {verb}."


def _by_drift(days: int | None) -> tuple[ProjectHealth, str] | None:
    """Sin línea base, o si no tenía fechas, no se opina."""
    if days is None:
        return None

    if days == 0:
        return ProjectHealth.EN_PLAZO, "Termina cuando decía su última línea base."

    count = abs(days)
    distance = "un día laboral" if count == 1 else f"{count} días laborales"
    level = _level(
        days,
        value_of(settings.PROJECT_RISK_DRIFT_DAYS),
        value_of(settings.PROJECT_LATE_DRIFT_DAYS),
    )

    return level, (
        f"Termina {distance} {'después' if days > 0 else 'antes'} de lo que decía su última "
        "línea base."
    )


def _level(value: int, risk: int, late: int) -> ProjectHealth:
    if value >= late:
        return ProjectHealth.ATRASADO

    return ProjectHealth.EN_RIESGO if value >= risk else ProjectHealth.EN_PLAZO
