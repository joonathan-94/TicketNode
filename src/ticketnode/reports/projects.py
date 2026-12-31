"""El reporte de proyectos: cuánto se termina, si se termina a tiempo y qué proyectos piden
atención (docs/06, RN-263). Para Supervisores y Administradores, como el panel de proyectos.

Cuenta los proyectos que esa persona ya puede ver, sin los personales: seguirlos sería medir a una
persona (RN-221).

- **La situación de los proyectos** es la de hoy y sale del panel (`projects/overview.py`).
- **Tareas terminadas y creadas:** las del período, de esos proyectos, también de los que ya
  terminaron. No cuentan las que tienen subtareas: su trabajo es el de ellas.
- **A tiempo:** de las terminadas que tenían fecha de término, las que no la pasaron.
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta

from sqlalchemy import Date, and_, cast, func, or_, select
from sqlalchemy.orm import aliased

from ..extensions import db
from ..formatting import app_zone
from ..models import (
    EstadoTareaProyecto,
    ProjectMethod,
    Proyecto,
    Tarea,
    TaskCategory,
    TipoTarea,
)
from ..models.tipo_tarea import MILESTONE_CODE
from ..projects.overview import Overview, load_overview
from ..projects.queries import visible_projects_condition
from ..security import can_view_every_technician_report
from ..sla import periods as sla_periods
from ..tickets.queries import local_days_conditions
from .queries import Period
from .trends import MAX_DAILY, _spans


@dataclass(frozen=True)
class ProjectReportFilters:
    period: Period
    group_id: int | None = None


@dataclass(frozen=True)
class TaskFigures:
    created: int
    finished: int
    on_time: int
    late: int

    @property
    def percent(self) -> int | None:
        total = self.on_time + self.late

        return round(self.on_time * 100 / total) if total else None


@dataclass(frozen=True)
class TaskSpan:
    first: date
    last: date
    created: int
    finished: int


@dataclass(frozen=True)
class ProjectReport:
    filters: ProjectReportFilters
    now: datetime
    overview: Overview
    tasks: TaskFigures
    tasks_before: TaskFigures
    spans: list[TaskSpan]
    # Las tareas terminadas en el período, por id de proyecto.
    finished_by_project: dict[int, int]


def build_project_report(
    user, filters: ProjectReportFilters, now: datetime | None = None
) -> ProjectReport:
    if not can_view_every_technician_report(user):
        raise PermissionError("Solo Supervisión puede ver el reporte de proyectos.")

    now = now or sla_periods.current_time()
    scope = _scope(user, filters)
    by_day = _by_day(filters.period, scope)

    return ProjectReport(
        filters=filters,
        now=now,
        overview=load_overview(user, now, group_id=filters.group_id),
        tasks=_figures(filters.period, scope),
        tasks_before=_figures(filters.period.previous(), scope),
        spans=[
            TaskSpan(
                span.first,
                span.last,
                *(
                    sum(found.get(span.first + timedelta(days=n), 0) for n in range(span.days))
                    for found in by_day
                ),
            )
            for span in _spans(filters.period, filters.period.days <= MAX_DAILY)
        ],
        finished_by_project=dict(
            db.session.execute(
                _tasks(Tarea.proyecto_id, func.count(Tarea.id), scope=scope)
                .where(_finished_in(filters.period))
                .group_by(Tarea.proyecto_id)
            ).all()
        ),
    )


def _scope(user, filters: ProjectReportFilters) -> list:
    child = aliased(Tarea)
    conditions = [
        visible_projects_condition(user),
        Proyecto.metodologia != ProjectMethod.PERSONAL.value,
        Tarea.activo.is_(True),
        # Lo cancelado no se terminó y un hito no es trabajo, como en el avance del proyecto.
        EstadoTareaProyecto.categoria != TaskCategory.CANCELADA.value,
        or_(Tarea.tipo_id.is_(None), TipoTarea.codigo != MILESTONE_CODE),
        ~db.exists()
        .where(child.tarea_padre_id == Tarea.id, child.activo.is_(True))
        .correlate(Tarea),
    ]

    if filters.group_id is not None:
        conditions.append(Proyecto.grupo_id == filters.group_id)

    return conditions


def _tasks(*columns, scope: list):
    return (
        select(*columns)
        .select_from(Tarea)
        .join(Proyecto, Proyecto.id == Tarea.proyecto_id)
        .join(EstadoTareaProyecto, EstadoTareaProyecto.id == Tarea.estado_id)
        .outerjoin(TipoTarea, TipoTarea.id == Tarea.tipo_id)
        .where(*scope)
    )


def _finished_in(period: Period):
    return Tarea.fecha_fin_real.between(period.first, period.last)


def _created_in(period: Period):
    return and_(*local_days_conditions(Tarea.fecha_creacion, period.first, period.last))


def _figures(period: Period, scope: list) -> TaskFigures:
    finished = _finished_in(period)

    return TaskFigures(
        *db.session.execute(
            _tasks(
                func.count(Tarea.id).filter(_created_in(period)),
                func.count(Tarea.id).filter(finished),
                func.count(Tarea.id).filter(finished, Tarea.fecha_fin_real <= Tarea.fecha_fin),
                func.count(Tarea.id).filter(finished, Tarea.fecha_fin_real > Tarea.fecha_fin),
                scope=scope,
            )
        ).one()
    )


def _by_day(period: Period, scope: list) -> tuple[dict[date, int], dict[date, int]]:
    """Las creadas y las terminadas de cada día."""
    created = cast(func.timezone(getattr(app_zone(), "key", "UTC"), Tarea.fecha_creacion), Date)

    def count(day, condition):
        return dict(
            db.session.execute(
                _tasks(day.label("day"), func.count(Tarea.id), scope=scope)
                .where(condition)
                .group_by("day")
            ).all()
        )

    return count(created, _created_in(period)), count(Tarea.fecha_fin_real, _finished_in(period))
