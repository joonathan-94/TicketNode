"""El panel de los proyectos, para Supervisores y Administradores (EVO-29; docs/06, RN-237).

Reúne los proyectos abiertos que esa persona ya puede ver, con lo que necesita atención primero. No
incluye los personales: seguirlos sería medir a una persona (RN-221). El número de consultas no
depende de cuántos proyectos haya.
"""

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from sqlalchemy.orm import joinedload, selectinload

from .. import settings
from ..configuration import value_of
from ..extensions import db
from ..formatting import local_day
from ..models import (
    ActualizacionEstado,
    ProjectHealth,
    ProjectMethod,
    ProjectState,
    Proyecto,
    ProyectoMiembro,
    Tarea,
)
from ..tasks.progress import progress_of
from ..tasks.queries import next_milestones, unassigned_tasks
from .health import Health, health_of
from .queries import (
    editable_project_condition,
    latest_changes,
    visible_projects_condition,
)
from .status_updates import WEEK, latest_updates


@dataclass(frozen=True)
class OverviewRow:
    project: Proyecto
    health: Health
    percent: int
    update: ActualizacionEstado | None
    unassigned: int
    milestone: Tarea | None
    changed: datetime
    # En curso y sin ningún cambio en los días que fijó el Administrador.
    inactive: bool
    # De equipo, en curso y sin contar cómo va en la última semana.
    untold: bool

    @property
    def running(self) -> bool:
        return self.project.estado == ProjectState.EN_CURSO


@dataclass(frozen=True)
class OverviewView:
    """Una forma de mirar el panel: qué filas quedan."""

    label: str
    keeps: Callable[[OverviewRow], bool]


def _at(level: ProjectHealth) -> Callable[[OverviewRow], bool]:
    return lambda row: row.health.level == level


ALL = "todos"
OVERVIEW_VIEWS = {
    ALL: OverviewView("Todos", lambda row: True),
    "atrasados": OverviewView("Atrasados", _at(ProjectHealth.ATRASADO)),
    "en-riesgo": OverviewView("En riesgo", _at(ProjectHealth.EN_RIESGO)),
    "en-plazo": OverviewView("En plazo", _at(ProjectHealth.EN_PLAZO)),
    "sin-fechas": OverviewView(
        "Sin fechas", lambda row: row.running and row.health.level is None
    ),
    "por-empezar": OverviewView(
        "Por empezar", lambda row: row.project.estado == ProjectState.PLANIFICADO
    ),
    "en-pausa": OverviewView("En pausa", lambda row: row.project.estado == ProjectState.EN_PAUSA),
    "vencidas": OverviewView("Con tareas vencidas", lambda row: row.health.overdue > 0),
    "sin-responsable": OverviewView("Con tareas sin responsable", lambda row: row.unassigned > 0),
    "sin-actividad": OverviewView("Sin actividad", lambda row: row.inactive),
    "sin-contar": OverviewView("Sin contar cómo van", lambda row: row.untold),
}


@dataclass(frozen=True)
class Overview:
    rows: list[OverviewRow]
    # Cuántos proyectos hay en cada vista.
    counts: dict[str, int]
    overdue: int
    unassigned: int

    def of(self, view: str) -> list[OverviewRow]:
        return [row for row in self.rows if OVERVIEW_VIEWS[view].keeps(row)]


def load_overview(user, now: datetime, *, group_id: int | None = None) -> Overview:
    today = local_day(now)
    conditions = [
        visible_projects_condition(user),
        editable_project_condition(),
        Proyecto.metodologia != ProjectMethod.PERSONAL.value,
    ]

    if group_id is not None:
        conditions.append(Proyecto.grupo_id == group_id)

    projects = list(
        db.session.scalars(
            db.select(Proyecto)
            .where(*conditions)
            .options(
                joinedload(Proyecto.grupo),
                selectinload(Proyecto.miembros_vigentes).joinedload(ProyectoMiembro.usuario),
            )
        )
    )
    progress = progress_of(projects)
    health = health_of(projects, progress, today)
    updates = latest_updates(projects)
    unassigned = unassigned_tasks(projects)
    milestones = next_milestones(projects, today)
    changes = latest_changes(projects)
    inactive_days = value_of(settings.INACTIVE_PROJECT_DAYS)
    quiet_since = now - timedelta(days=inactive_days)
    rows = []

    for project in projects:
        running = project.estado == ProjectState.EN_CURSO
        update = updates.get(project.id)
        rows.append(
            OverviewRow(
                project,
                health[project.id],
                progress[project.id].percent,
                update,
                unassigned.get(project.id, 0),
                milestones.get(project.id),
                changes[project.id],
                inactive=running and inactive_days > 0 and changes[project.id] < quiet_since,
                untold=running and project.es_de_equipo and _untold(project, update, today),
            )
        )

    rows.sort(key=_urgency)
    counts = Counter(
        key for row in rows for key, view in OVERVIEW_VIEWS.items() if view.keeps(row)
    )

    return Overview(
        rows,
        {key: counts[key] for key in OVERVIEW_VIEWS},
        overdue=sum(row.health.overdue for row in rows),
        unassigned=sum(row.unassigned for row in rows),
    )


def _untold(project: Proyecto, update: ActualizacionEstado | None, today: date) -> bool:
    """Uno que empezó hace menos de una semana todavía está a tiempo."""
    told = project.fecha_inicio_real if update is None else local_day(update.fecha_hora)

    return told is not None and told <= today - WEEK


_LEVELS = [ProjectHealth.ATRASADO, ProjectHealth.EN_RIESGO, ProjectHealth.EN_PLAZO, None]


def _urgency(row: OverviewRow) -> tuple:
    """Lo que está peor, primero; lo que no está en curso, al final."""
    return (
        not row.running,
        _LEVELS.index(row.health.level),
        row.project.fecha_fin or date.max,
        row.project.id,
    )
