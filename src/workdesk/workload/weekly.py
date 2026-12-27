"""La carga de cada persona por semana: sus tickets y sus tareas frente a sus horas (docs/06, RN-230
a RN-232).

Es una **estimación** para decidir, no una medida del trabajo de nadie:

- **Tareas:** lo que le queda a cada una (su estimación en horas, menos el avance), repartido entre
  sus responsables y entre los días laborales que le quedan.
- **Tickets activos:** `WORKLOAD_HOURS_PER_TICKET` horas cada uno, repartidas en los próximos
  `TICKET_DAYS` días laborales.
- **Horas disponibles:** las del calendario laboral, menos sus ausencias.

Lo que no se puede poner en una semana (tareas sin fechas, sin estimación o estimadas en puntos) se
dice aparte: nunca se inventa. De una tarea de un proyecto que no ve quien mira solo llegan sus
horas: ni el título ni el proyecto salen de la consulta.
"""

from collections.abc import Collection, Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum

from sqlalchemy import case, func, or_
from sqlalchemy.orm import aliased

from .. import settings
from ..absences.queries import (
    active_ticket_counts,
    managed_people_condition,
    periods_between,
)
from ..configuration import value_of
from ..extensions import db
from ..formatting import format_number
from ..models import (
    AwayPeriod,
    EstadoTareaProyecto,
    Grupo,
    ProjectMethod,
    ProjectState,
    Proyecto,
    ProyectoMiembro,
    Tarea,
    TareaResponsable,
    TaskCategory,
    TipoTarea,
    User,
    UsuarioGrupo,
)
from ..models.tarea import FINISHED_CATEGORIES
from ..models.tipo_tarea import MILESTONE_CODE
from ..projects.queries import visible_projects_condition
from ..search import escape_like
from ..tasks.workdays import Workdays

WEEKS = 6
TICKET_DAYS = 5
PAGE_SIZE = 25
MAX_SEARCH_LENGTH = 100
# Hasta qué porcentaje de sus horas se dice que a alguien le queda espacio.
ROOM_LIMIT = 80

ZERO = Decimal(0)
# Un proyecto en pausa no pide trabajo ahora.
_WORKING_STATES = (ProjectState.PLANIFICADO.value, ProjectState.EN_CURSO.value)


class Level(StrEnum):
    LIBRE = "LIBRE"
    CON_ESPACIO = "CON_ESPACIO"
    COMPLETA = "COMPLETA"
    EXCEDIDA = "EXCEDIDA"
    AUSENTE = "AUSENTE"
    AUSENTE_CON_TRABAJO = "AUSENTE_CON_TRABAJO"
    SIN_JORNADA = "SIN_JORNADA"


LEVEL_LABELS = {
    Level.LIBRE: "Libre",
    Level.CON_ESPACIO: "Con espacio",
    Level.COMPLETA: "Completa",
    Level.EXCEDIDA: "Excedida",
    Level.AUSENTE: "Ausente",
    Level.AUSENTE_CON_TRABAJO: "Ausente",
    Level.SIN_JORNADA: "Sin días laborales",
}

LEVEL_TONES = {
    Level.LIBRE: "gray",
    Level.CON_ESPACIO: "green",
    Level.COMPLETA: "amber",
    Level.EXCEDIDA: "red",
    Level.AUSENTE: "slate",
    Level.AUSENTE_CON_TRABAJO: "red",
    Level.SIN_JORNADA: "gray",
}


@dataclass(frozen=True)
class Week:
    """De lunes a domingo; la primera empieza en el próximo día laboral, que puede ser hoy."""

    first: date
    last: date

    @property
    def monday(self) -> date:
        return self.first - timedelta(days=self.first.weekday())

    @property
    def partial(self) -> bool:
        return self.first != self.monday


@dataclass
class WeekLoad:
    """Las horas de una persona en una semana."""

    week: Week
    # Las de su jornada, y las que quedan al quitar sus ausencias.
    working: Decimal
    available: Decimal
    tickets: Decimal = ZERO
    tasks: Decimal = ZERO
    # De proyectos que no ve quien mira.
    others: Decimal = ZERO

    @property
    def total(self) -> Decimal:
        return self.tickets + self.tasks + self.others

    @property
    def away(self) -> bool:
        return self.available < self.working

    @property
    def level(self) -> Level:
        if not self.total:
            if self.available:
                return Level.LIBRE

            return Level.AUSENTE if self.away else Level.SIN_JORNADA

        if not self.available:
            return Level.AUSENTE_CON_TRABAJO

        if self.total > self.available:
            return Level.EXCEDIDA

        has_room = self.total * 100 <= self.available * ROOM_LIMIT

        return Level.CON_ESPACIO if has_room else Level.COMPLETA

    @property
    def label(self) -> str:
        return LEVEL_LABELS[self.level]

    @property
    def tone(self) -> str:
        return LEVEL_TONES[self.level]


@dataclass(frozen=True)
class TaskLoad:
    """Lo que una tarea le pide a una de sus personas. Sin título ni proyecto si no se puede ver."""

    visible: bool
    number: int | None
    title: str | None
    project_number: int | None
    project: str | None
    start: date | None
    end: date | None
    # `None` si no está estimada en horas.
    hours: Decimal | None
    # Cuántas de esas horas caen en cada semana.
    by_week: tuple[Decimal, ...] = ()
    late: bool = False

    @property
    def code(self) -> str:
        return f"T-{self.number}"

    @property
    def dated(self) -> bool:
        return self.start is not None or self.end is not None


@dataclass
class PersonLoad:
    person: User
    weeks: list[WeekLoad]
    tickets: int = 0
    tasks: list[TaskLoad] = field(default_factory=list)
    away: list[AwayPeriod] = field(default_factory=list)

    @property
    def visible_tasks(self) -> list[TaskLoad]:
        return [task for task in self.tasks if task.visible]

    @property
    def undated_hours(self) -> Decimal:
        return sum((t.hours for t in self.tasks if t.hours and not t.dated), ZERO)

    @property
    def without_hours(self) -> int:
        """Cuántas no se pueden sumar: sin estimar o estimadas en puntos."""
        return sum(task.hours is None for task in self.tasks)

    @property
    def hidden_without_hours(self) -> int:
        return sum(task.hours is None and not task.visible for task in self.tasks)


@dataclass(frozen=True)
class LoadFilters:
    """Ya validados. `project` es un proyecto que ve quien mira."""

    text: str = ""
    group_id: int | None = None
    project: Proyecto | None = None

    def params(self) -> dict:
        return {
            "q": self.text or None,
            "grupo": self.group_id,
            "proyecto": None if self.project is None else self.project.public_id,
        }


def short_hours(hours: Decimal) -> str:
    """Con un decimal como mucho: es una estimación."""
    return format_number(hours.quantize(Decimal("0.1"), ROUND_HALF_UP))


# --- Quiénes ----------------------------------------------------------------------------------


def list_people(user: User, filters: LoadFilters, page: int = 1):
    """Una página de las personas cuya carga ve `user`, por orden alfabético: no es un ranking."""
    statement = db.select(User).where(managed_people_condition(user))
    text = filters.text.strip()[:MAX_SEARCH_LENGTH]

    if text:
        pattern = f"%{escape_like(text)}%"
        statement = statement.where(
            or_(
                User.username.ilike(pattern, escape="\\"),
                (User.nombre + " " + User.apellido).ilike(pattern, escape="\\"),
            )
        )

    if filters.group_id is not None:
        statement = statement.where(
            User.id.in_(
                db.select(UsuarioGrupo.usuario_id).where(
                    UsuarioGrupo.grupo_id == filters.group_id, UsuarioGrupo.fecha_fin.is_(None)
                )
            )
        )

    if filters.project is not None:
        statement = statement.where(
            User.id.in_(
                db.select(ProyectoMiembro.usuario_id).where(
                    ProyectoMiembro.proyecto_id == filters.project.id,
                    ProyectoMiembro.fecha_fin.is_(None),
                )
            )
        )

    return db.paginate(
        statement.order_by(func.lower(User.apellido), func.lower(User.nombre), User.id),
        page=page,
        per_page=PAGE_SIZE,
        max_per_page=PAGE_SIZE,
        error_out=False,
    )


def list_load_groups(user: User) -> list[Grupo]:
    """Los grupos en los que hay alguien cuya carga ve `user`."""
    return list(
        db.session.scalars(
            db.select(Grupo)
            .where(
                Grupo.activo.is_(True),
                Grupo.id.in_(
                    db.select(UsuarioGrupo.grupo_id)
                    .join(User, User.id == UsuarioGrupo.usuario_id)
                    .where(UsuarioGrupo.fecha_fin.is_(None), managed_people_condition(user))
                ),
            )
            .order_by(func.lower(Grupo.nombre), Grupo.id)
        )
    )


def person_in_charge(user: User, person_id: int) -> User | None:
    """Esa persona, si `user` puede ver su carga."""
    return db.session.scalar(
        db.select(User).where(User.id == person_id, managed_people_condition(user))
    )


# --- La carga ---------------------------------------------------------------------------------


def coming_weeks(today: date, workdays: Workdays) -> list[Week]:
    first = workdays.starting(today)
    monday = first - timedelta(days=first.weekday())
    mondays = [monday + timedelta(weeks=number) for number in range(WEEKS)]

    return [Week(max(day, first), day + timedelta(days=6)) for day in mondays]


def load_of(
    people: Iterable[User], viewer: User, today: date, workdays: Workdays | None = None
) -> list[PersonLoad]:
    """La carga de cada persona desde hoy, en el mismo orden. No comprueba que `viewer` pueda verla:
    lo hacen `list_people` y `person_in_charge`. Tres consultas, sin importar cuántas sean."""
    people = list(people)
    ids = [person.id for person in people]
    workdays = workdays or Workdays()
    weeks = coming_weeks(today, workdays)
    away = periods_between(ids, weeks[0].first, weeks[-1].last)
    tickets = active_ticket_counts(ids)
    tasks = _open_tasks(ids, viewer, weeks, today, workdays)
    # Los tickets no tienen fechas: son trabajo de ahora.
    ticket_shares = _spread(
        weeks[0].first,
        workdays.ending(workdays.moved(weeks[0].first, TICKET_DAYS)),
        weeks,
        workdays,
    )
    hours_per_ticket = value_of(settings.WORKLOAD_HOURS_PER_TICKET)
    loads = []

    for person in people:
        own = PersonLoad(
            person,
            [_empty_week(week, away.get(person.id, []), workdays) for week in weeks],
            tickets.get(person.id, 0),
            tasks.get(person.id, []),
            away.get(person.id, []),
        )

        for position, load in enumerate(own.weeks):
            load.tickets = own.tickets * hours_per_ticket * ticket_shares[position]

            for task in own.tasks:
                if task.by_week and task.visible:
                    load.tasks += task.by_week[position]
                elif task.by_week:
                    load.others += task.by_week[position]

        loads.append(own)

    return loads


def _empty_week(week: Week, away: list[AwayPeriod], workdays: Workdays) -> WeekLoad:
    load = WeekLoad(week, ZERO, ZERO)

    for offset in range((week.last - week.first).days + 1):
        day = week.first + timedelta(days=offset)
        hours = workdays.hours(day)
        # La mañana y la tarde de un día pueden ser dos ausencias.
        missing = sum(
            (Decimal("0.5") if period.half else Decimal(1) for period in away if period.includes(day)),
            ZERO,
        )
        load.working += hours
        load.available += hours * (1 - min(missing, Decimal(1)))

    return load


def _spread(first: date, last: date, weeks: list[Week], workdays: Workdays) -> tuple[Decimal, ...]:
    """Qué parte de lo que va de `first` a `last` cae en cada semana, según sus días laborales."""
    days = workdays.length(first, last)

    if not days:
        # Solo toca un fin de semana o un feriado: cuenta el día laboral siguiente.
        first = last = workdays.starting(first)
        days = 1

    return tuple(
        Decimal(workdays.length(max(first, week.first), min(last, week.last))) / days
        if max(first, week.first) <= min(last, week.last)
        else ZERO
        for week in weeks
    )


def _open_tasks(
    people: Collection[int], viewer: User, weeks: list[Week], today: date, workdays: Workdays
) -> dict[int, list[TaskLoad]]:
    if not people or not value_of(settings.PROJECTS_ENABLED):
        return {}

    found: dict[int, list[TaskLoad]] = {}

    for row in db.session.execute(_tasks_statement(people, viewer)):
        hours = None if row.horas is None else row.horas / row.personas
        shares: tuple[Decimal, ...] = ()
        start, end = row.fecha_inicio, row.fecha_fin

        if hours and (start or end):
            # Lo que ya venció, o ya empezó, se hace desde ahora.
            last = max(end or start, weeks[0].first)
            first = max(start or end, weeks[0].first)
            shares = tuple(hours * part for part in _spread(first, last, weeks, workdays))

        found.setdefault(row.usuario_id, []).append(
            TaskLoad(
                visible=row.visible,
                number=row.numero,
                title=row.titulo,
                project_number=row.proyecto_numero,
                project=row.proyecto,
                start=start,
                end=end,
                hours=hours,
                by_week=shares,
                late=end is not None and end < today,
            )
        )

    return found


def _tasks_statement(people: Collection[int], viewer: User):
    """Una fila por persona y tarea abierta. No cuentan los hitos ni las que tienen subtareas: el
    trabajo está en ellas."""
    visible = visible_projects_condition(viewer)
    child, child_state = aliased(Tarea), aliased(EstadoTareaProyecto)
    has_subtasks = (
        db.exists()
        .where(
            child.proyecto_id == Tarea.proyecto_id,
            child.tarea_padre_id == Tarea.id,
            child_state.id == child.estado_id,
            child_state.categoria != TaskCategory.CANCELADA.value,
        )
        .correlate(Tarea)
    )
    other = aliased(TareaResponsable)
    assigned = (
        db.select(func.count())
        .where(other.tarea_id == Tarea.id, other.fecha_desasignacion.is_(None))
        .correlate(Tarea)
        .scalar_subquery()
    )

    return (
        db.select(
            TareaResponsable.usuario_id,
            visible.label("visible"),
            case((visible, Tarea.public_id)).label("numero"),
            case((visible, Tarea.titulo)).label("titulo"),
            case((visible, Proyecto.public_id)).label("proyecto_numero"),
            case((visible, Proyecto.nombre)).label("proyecto"),
            Tarea.fecha_inicio,
            Tarea.fecha_fin,
            # En puntos no hay horas que sumar.
            case(
                (
                    Proyecto.metodologia != ProjectMethod.SCRUM.value,
                    Tarea.estimacion * (100 - Tarea.avance) / 100,
                )
            ).label("horas"),
            assigned.label("personas"),
        )
        .join(Tarea, Tarea.id == TareaResponsable.tarea_id)
        .join(Proyecto, Proyecto.id == Tarea.proyecto_id)
        .join(EstadoTareaProyecto, EstadoTareaProyecto.id == Tarea.estado_id)
        .outerjoin(TipoTarea, TipoTarea.id == Tarea.tipo_id)
        .where(
            TareaResponsable.usuario_id.in_(people),
            TareaResponsable.fecha_desasignacion.is_(None),
            EstadoTareaProyecto.categoria.not_in([c.value for c in FINISHED_CATEGORIES]),
            Proyecto.estado.in_(_WORKING_STATES),
            Proyecto.fecha_archivado.is_(None),
            TipoTarea.codigo.is_distinct_from(MILESTONE_CODE),
            ~has_subtasks,
        )
        .order_by(
            Tarea.fecha_fin.asc().nulls_last(), Tarea.fecha_inicio.asc().nulls_last(), Tarea.id
        )
    )
