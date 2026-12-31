"""El avance de un sprint día a día y la velocidad del equipo (docs/06, RN-214 y RN-215).

Nada de esto se guarda: se reconstruye con lo que ya cuentan `tareas_sprints` (cuándo entró y salió
cada tarea) y el historial (cuándo cambió su estado o su estimación). Son datos del equipo: aquí no
aparece quién hizo cada cosa.
"""

from bisect import bisect_right
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from math import ceil

from sqlalchemy import and_, case, func, or_

from ..cleaning import parse_decimal
from ..extensions import db
from ..formatting import local_day, start_of_local_day
from ..models import (
    EstadoTareaProyecto,
    ProjectEvent,
    ProjectHistory,
    Proyecto,
    Sprint,
    Tarea,
    TareaSprint,
    TaskCategory,
    TipoTarea,
)
from ..models.tarea import FINISHED_CATEGORIES
from ..models.tipo_tarea import MILESTONE_CODE
from ..tasks.views import is_card, project_tasks
from ..tasks.workdays import ONE_DAY, Workdays

# Un sprint dura hasta 60 días; uno que nadie cierra no puede crecer sin fin.
MAX_CHART_DAYS = 90
# Cuántos sprints cerrados se dibujan y con cuántos, los últimos, se saca el promedio.
SHOWN_SPRINTS = 8
AVERAGED_SPRINTS = 3

ZERO = Decimal(0)


# --- Lo que le pasó a cada tarea -------------------------------------------------------------


@dataclass(frozen=True)
class _Moment:
    """Una tarea en un momento dado."""

    present: bool
    category: str
    amount: Decimal

    @property
    def counts(self) -> bool:
        """Una cancelada no cuenta, como en la carga del sprint."""
        return self.present and self.category != TaskCategory.CANCELADA

    @property
    def done(self) -> bool:
        return self.counts and self.category == TaskCategory.HECHA


@dataclass
class _Story:
    number: int
    title: str
    category: str
    amount: Decimal
    # Cuándo entró y cuándo salió. Sin salida, o si salió al cerrarse el sprint, estuvo hasta el fin.
    stays: list[tuple[datetime, datetime | None]] = field(default_factory=list)
    # Cuándo cambió y a qué categoría; cuándo cambió la estimación y cuánto era antes.
    states: list[tuple[datetime, str]] = field(default_factory=list)
    estimates: list[tuple[datetime, Decimal]] = field(default_factory=list)

    def at(self, moment: datetime) -> _Moment:
        return _Moment(
            any(start <= moment and (end is None or end > moment) for start, end in self.stays),
            self._category_at(moment),
            next((before for when, before in self.estimates if when > moment), self.amount),
        )

    def _category_at(self, moment: datetime) -> str:
        known = bisect_right(self.states, moment, key=lambda change: change[0])

        if known == len(self.states):
            return self.category

        # Una tarea no nace terminada.
        return self.states[known - 1][1] if known else TaskCategory.POR_HACER


def _stories(sprint: Sprint) -> list[_Story]:
    rows = db.session.execute(
        db.select(
            Tarea.id,
            Tarea.public_id,
            Tarea.titulo,
            Tarea.estimacion,
            EstadoTareaProyecto.categoria,
            TareaSprint.fecha_inicio,
            case((~TareaSprint.pendiente, TareaSprint.fecha_fin)),
        )
        .join(TareaSprint, TareaSprint.tarea_id == Tarea.id)
        .join(EstadoTareaProyecto, EstadoTareaProyecto.id == Tarea.estado_id)
        .where(TareaSprint.sprint_id == sprint.id)
        .order_by(TareaSprint.fecha_inicio, Tarea.public_id)
    )
    stories: dict[int, _Story] = {}

    for task_id, number, title, estimate, category, start, end in rows:
        story = stories.setdefault(task_id, _Story(number, title, category, estimate or ZERO))
        story.stays.append((start, end))

    if stories:
        _read_changes(sprint, stories)

    return list(stories.values())


def _read_changes(sprint: Sprint, stories: dict[int, _Story]) -> None:
    old, new = ProjectHistory.valor_anterior, ProjectHistory.valor_nuevo
    state_changed = ProjectHistory.tipo_evento == ProjectEvent.TAREA_ESTADO_CAMBIADO
    names: dict[str, str] | None = None

    for task_id, moment, is_state, category, name, estimate in db.session.execute(
        db.select(
            ProjectHistory.tarea_id,
            ProjectHistory.fecha_hora,
            state_changed,
            ProjectHistory.contexto["categoria"].astext,
            new["estado"].astext,
            old["estimacion"].astext,
        )
        .where(
            ProjectHistory.tarea_id.in_(stories),
            or_(
                state_changed,
                and_(
                    ProjectHistory.tipo_evento == ProjectEvent.TAREA_MODIFICADA,
                    new.has_key("estimacion"),
                ),
            ),
        )
        .order_by(ProjectHistory.fecha_hora, ProjectHistory.id)
    ):
        story = stories[task_id]

        if not is_state:
            story.estimates.append((moment, parse_decimal(estimate) or ZERO))
            continue

        if category is None:
            # Un cambio anterior a `v2.2.0` no guardaba la categoría: se busca por el nombre.
            if names is None:
                names = category_names(sprint.proyecto_id)

            category = names.get(name, TaskCategory.EN_CURSO.value)

        story.states.append((moment, category))


def category_names(project_id: int) -> dict[str, str]:
    """La categoría de cada estado del proyecto, por el nombre que tiene ahora."""
    return dict(
        db.session.execute(
            db.select(EstadoTareaProyecto.nombre, EstadoTareaProyecto.categoria).where(
                EstadoTareaProyecto.proyecto_id == project_id
            )
        ).all()
    )


# --- El avance de un sprint ------------------------------------------------------------------


@dataclass(frozen=True)
class DayProgress:
    """Cómo terminó un día. El primero, sin `day`, es cómo empezó el sprint."""

    day: date | None
    works: bool
    # Lo que faltaría a ritmo parejo; None si el sprint terminaba antes de empezar.
    ideal: Decimal | None
    # None en un día que todavía no llega.
    total: Decimal | None = None
    done: Decimal | None = None

    @property
    def reached(self) -> bool:
        return self.total is not None

    @property
    def left(self) -> Decimal | None:
        return None if self.total is None else self.total - self.done


@dataclass(frozen=True)
class ScopeChange:
    """Lo que cambió el total del sprint después de iniciarlo."""

    day: date
    number: int
    title: str
    text: str
    difference: Decimal


@dataclass(frozen=True)
class SprintProgress:
    # Sin ninguna estimación, se cuentan tareas.
    in_points: bool
    days: list[DayProgress]
    changes: list[ScopeChange]
    # El sprint siguió abierto más días de los que se dibujan.
    cut: bool

    @property
    def reached(self) -> list[DayProgress]:
        return [day for day in self.days if day.reached]

    @property
    def last(self) -> DayProgress:
        return self.reached[-1]

    @property
    def behind(self) -> Decimal | None:
        """Cuánto falta de más respecto del ritmo parejo, o None si va al día. El último día se
        compara con lo que tocaba al empezarlo: hoy todavía no termina."""
        previous = self.reached[-2:][0].ideal

        if previous is None or self.last.left <= previous:
            return None

        return self.last.left - previous


def sprint_progress(sprint: Sprint, *, now: datetime, workdays: Workdays) -> SprintProgress | None:
    """El avance de un sprint iniciado; None si no empezó o nunca tuvo tareas."""
    if sprint.fecha_iniciado is None:
        return None

    stories = _stories(sprint)

    if not stories:
        return None

    first = local_day(sprint.fecha_iniciado)
    until = sprint.fecha_terminado or now
    reached = max(first, local_day(until))
    last = min(max(sprint.fecha_fin, reached), first + timedelta(days=MAX_CHART_DAYS - 1))
    all_days = [first + timedelta(days=n) for n in range((last - first).days + 1)]
    # El comienzo y el final de cada día que ya llegó; el del último es ahora, o al cerrarlo.
    moments = [sprint.fecha_iniciado] + [
        min(until, start_of_local_day(day + ONE_DAY) - timedelta(microseconds=1))
        for day in all_days
        if day <= reached
    ]
    told = [(story, [story.at(moment) for moment in moments]) for story in stories]
    in_points = any(at.amount for _story, line in told for at in line if at.counts)

    if not in_points:
        told = [(story, [replace(at, amount=Decimal(1)) for at in line]) for story, line in told]

    totals = [
        (
            sum((line[n].amount for _story, line in told if line[n].counts), ZERO),
            sum((line[n].amount for _story, line in told if line[n].done), ZERO),
        )
        for n in range(len(moments))
    ]
    ideals = _even_pace(totals[0][0] - totals[0][1], all_days, sprint.fecha_fin, workdays)
    known = [*totals, *[(None, None)] * (len(all_days) + 1 - len(totals))]
    days = [
        DayProgress(day, day is None or workdays.works(day), ideal, total, done)
        for day, ideal, (total, done) in zip([None, *all_days], ideals, known, strict=True)
    ]

    return SprintProgress(
        in_points, days, list(_changes(told, all_days)), cut=reached > last
    )


def _even_pace(
    left: Decimal, days: list[date], end: date, workdays: Workdays
) -> list[Decimal | None]:
    """Lo que faltaría al empezar y al final de cada día, bajando lo mismo cada día laboral hasta
    llegar a cero el último."""
    first = days[0]

    if end < first:
        return [None] * (len(days) + 1)

    length = workdays.length(first, end)

    def share(day: date) -> Decimal:
        if day >= end:
            return Decimal(1)

        if length:
            return Decimal(workdays.length(first, day)) / length

        # Todo cae en días sin trabajo: se reparte entre ellos.
        return Decimal((day - first).days + 1) / ((end - first).days + 1)

    return [left, *(left * (1 - share(day)) for day in days)]


def _changes(told, days: list[date]) -> Iterable[ScopeChange]:
    """Lo que entró, salió o cambió de tamaño, comparando cada día con el anterior: lo que se hizo
    y se deshizo el mismo día no aparece."""
    found = []

    for story, line in told:
        for day, before, after in zip(days, line, line[1:], strict=False):
            old = before.amount if before.counts else ZERO
            new = after.amount if after.counts else ZERO

            if before.counts == after.counts and old == new:
                continue

            found.append(
                ScopeChange(day, story.number, story.title, _reason(before, after), new - old)
            )

    return sorted(found, key=lambda change: change.day)


def _reason(before: _Moment, after: _Moment) -> str:
    if before.counts and after.counts:
        return "Cambió su estimación"

    if after.counts:
        return "Se retomó" if before.present else "Entró"

    return "Se canceló" if after.present else "Salió"


# --- La velocidad ----------------------------------------------------------------------------


@dataclass(frozen=True)
class Velocity:
    """Cuánto termina el equipo en cada sprint. `sprints` va del más antiguo al último."""

    sprints: list[Sprint]

    @property
    def averaged(self) -> list[Sprint]:
        return self.sprints[-AVERAGED_SPRINTS:]

    @property
    def average(self) -> Decimal | None:
        """Los puntos por sprint de los últimos, o None si todavía no se puede decir."""
        done = sum((sprint.completado for sprint in self.averaged), ZERO)

        return round(done / len(self.averaged), 1) if done else None

    @property
    def fulfilled(self) -> int | None:
        """Qué porcentaje de lo comprometido se terminó en los últimos. Pasa de 100 si se hizo más."""
        committed = sum((sprint.comprometido for sprint in self.averaged), ZERO)
        done = sum((sprint.completado for sprint in self.averaged), ZERO)

        return round(100 * done / committed) if committed else None


def velocity_of(closed: Iterable[Sprint]) -> Velocity:
    """`closed` son los cerrados, del último al primero, como los entrega `list_sprints`."""
    return Velocity(list(closed)[:SHOWN_SPRINTS][::-1])


@dataclass(frozen=True)
class Outlook:
    """Lo que queda por hacer en el proyecto, dentro y fuera de los sprints."""

    amount: Decimal
    unestimated: int

    def sprints_left(self, velocity: Velocity) -> int | None:
        """Cuántos sprints tomaría a la velocidad de los últimos."""
        return ceil(self.amount / velocity.average) if self.amount and velocity.average else None


def outlook(project: Proyecto) -> Outlook:
    amount, unestimated = db.session.execute(
        project_tasks(
            project,
            func.coalesce(func.sum(Tarea.estimacion), 0),
            func.count().filter(
                Tarea.estimacion.is_(None), TipoTarea.codigo.is_distinct_from(MILESTONE_CODE)
            ),
        )
        .outerjoin(TipoTarea, TipoTarea.id == Tarea.tipo_id)
        .where(
            EstadoTareaProyecto.categoria.not_in([c.value for c in FINISHED_CATEGORIES]), is_card()
        )
    ).one()

    return Outlook(amount, unestimated)
