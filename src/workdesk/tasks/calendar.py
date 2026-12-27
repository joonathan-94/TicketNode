"""El calendario: las tareas y los hitos de los proyectos, por mes o por semana (docs/06, RN-208).

Cada semana es una fila de siete columnas y cada tarea, una barra que ocupa las de sus días. El
navegador las acomoda una bajo otra (`calendar.css`); aquí se calcula lo mismo solo para saber
cuáles no caben.
"""

from collections import Counter
from collections.abc import Collection, Iterable
from dataclasses import asdict, dataclass, replace
from datetime import date, timedelta
from enum import StrEnum
from functools import cached_property

from sqlalchemy import func
from sqlalchemy.orm import aliased, contains_eager, selectinload

from ..extensions import db
from ..models import (
    EstadoTareaProyecto,
    ProjectState,
    Proyecto,
    Tarea,
    TareaResponsable,
    TaskCategory,
    TipoTarea,
    User,
)
from ..models.tipo_tarea import MILESTONE_CODE
from ..projects.queries import visible_projects_condition
from ..sla.work_calendar import describe_calendar, resolve_work_calendar
from .queries import assigned_to

# Las filas de una semana que caben en el mes. Si hacen falta más, la última dice cuántas quedan.
MONTH_ROWS = 4

# Lo que se dibuja de una vez. Con más no se distingue nada; la página lo dice.
MAX_SHOWN = 500

MONTHS = (
    "enero", "febrero", "marzo", "abril", "mayo", "junio",
    "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre",
)  # fmt: skip

ONE_DAY = timedelta(days=1)


class Period(StrEnum):
    MES = "mes"
    SEMANA = "semana"


# --- Qué días se muestran --------------------------------------------------------------------


@dataclass(frozen=True)
class Span:
    """Los días del mes o de la semana que contiene a `day`."""

    period: Period
    day: date

    @cached_property
    def first(self) -> date:
        if self.period == Period.SEMANA:
            return _monday(self.day)

        return self.day.replace(day=1)

    @cached_property
    def last(self) -> date:
        if self.period == Period.SEMANA:
            return self.first + timedelta(days=6)

        return (self.first + timedelta(days=31)).replace(day=1) - ONE_DAY

    @property
    def mondays(self) -> list[date]:
        """Las semanas que se dibujan: en un mes, enteras aunque empiecen o terminen fuera."""
        start = _monday(self.first)

        return [
            start + timedelta(weeks=number)
            for number in range(((self.last - start).days // 7) + 1)
        ]

    @property
    def title(self) -> str:
        if self.period == Period.MES:
            return f"{MONTHS[self.first.month - 1].capitalize()} {self.first.year}"

        return days_text(self.first, self.last, year=True)

    def __contains__(self, day: date) -> bool:
        return self.first <= day <= self.last


def _monday(day: date) -> date:
    return day - timedelta(days=day.weekday())


def days_text(first: date, last: date, *, year: bool = False) -> str:
    """«4 al 10 de enero»; el mes y el año del primero, solo si cambian."""
    end = f"{last.day} de {MONTHS[last.month - 1]}" + (f" de {last.year}" if year else "")
    start = str(first.day)

    if first.month != last.month:
        start += f" de {MONTHS[first.month - 1]}"

    if year and first.year != last.year:
        start += f" de {first.year}"

    return f"{start} al {end}"


# --- Qué eligió ver cada persona -------------------------------------------------------------


@dataclass(frozen=True)
class Layers:
    """Se guardan en su cuenta. De los proyectos se recuerdan los que ocultó: uno nuevo se ve."""

    tareas: bool = True
    hitos: bool = True
    mias: bool = False
    hechas: bool = True
    ocultos: frozenset[int] = frozenset()


LAYER_LABELS = {
    "tareas": "Tareas",
    "hitos": "Hitos",
    "mias": "Solo las mías",
    "hechas": "Tareas hechas",
}


def layers_of(user: User) -> Layers:
    saved = user.capas_calendario

    return Layers(
        **{name: saved[name] for name in LAYER_LABELS if name in saved},
        ocultos=frozenset(saved.get("ocultos", ())),
    )


def save_layers(
    user: User, chosen: Collection[str], *, listed: Collection[int], shown: Collection[int]
) -> None:
    """Guarda las capas marcadas. De los proyectos, solo decide sobre los que estaban en la lista
    (`listed`): los de otros meses quedan como estaban. No hace commit."""
    hidden = (layers_of(user).ocultos - set(listed)) | (set(listed) - set(shown))

    if hidden:
        # Los que ya no puede ver no se recuerdan, y tampoco un número inventado.
        hidden = db.session.scalars(
            db.select(Proyecto.public_id).where(
                Proyecto.public_id.in_(hidden), visible_projects_condition(user)
            )
        )

    layers = Layers(**{name: name in chosen for name in LAYER_LABELS})
    user.capas_calendario = {**asdict(layers), "ocultos": sorted(hidden)}


# --- Lo que se dibuja ------------------------------------------------------------------------


@dataclass(frozen=True)
class Bar:
    """El trozo de una tarea que cae en una semana."""

    task: Tarea
    # La columna en que empieza (el lunes es 1) y cuántas ocupa.
    column: int
    days: int
    # Si viene de antes o sigue después de lo que se ve de ella en esta semana.
    before: bool
    after: bool
    late: bool
    # No cabe en el mes: está en la cuenta de «más».
    extra: bool = False

    @property
    def columns(self) -> range:
        return range(self.column, self.column + self.days)


@dataclass(frozen=True)
class Day:
    date: date
    works: bool
    # El nombre del feriado.
    holiday: str | None
    # Fuera del mes que se mira.
    outside: bool
    today: bool
    # Cuántas tareas de ese día no caben.
    more: int


@dataclass(frozen=True)
class Week:
    days: list[Day]
    bars: list[Bar]

    @property
    def label(self) -> str:
        return days_text(self.days[0].date, self.days[-1].date)

    @property
    def crowded(self) -> bool:
        return any(day.more for day in self.days)


@dataclass(frozen=True)
class Calendar:
    span: Span
    weeks: list[Week]
    layers: Layers
    # Los proyectos con algo en estos días, también los ocultos.
    projects: list[Proyecto]
    # Hay más tareas de las que se dibujan.
    cut: bool

    @property
    def empty(self) -> bool:
        return not any(week.bars for week in self.weeks)


def load_calendar(user: User, span: Span, today: date) -> Calendar:
    layers = layers_of(user)
    mondays = span.mondays
    first, last = mondays[0], mondays[-1] + timedelta(days=6)
    projects = _projects(user, first, last)
    shown = [project.id for project in projects if project.public_id not in layers.ocultos]
    tasks = _tasks(user, first, last, layers, shown) if shown else []
    work = resolve_work_calendar()
    holidays = {each.fecha: each.nombre for each in describe_calendar(work).holidays}

    return Calendar(
        span,
        [
            _week(monday, tasks[:MAX_SHOWN], span, today, work.clock.is_workday, holidays)
            for monday in mondays
        ],
        layers,
        projects,
        len(tasks) > MAX_SHOWN,
    )


def _start(task=Tarea):
    return func.coalesce(task.fecha_inicio, task.fecha_fin)


def _end(task=Tarea):
    return func.coalesce(task.fecha_fin, task.fecha_inicio)


def _between(statement, user: User, first: date, last: date):
    """Las tareas con algún día en esas fechas, de los proyectos que `user` puede ver.

    Quedan fuera las canceladas, los proyectos cancelados o archivados y las tareas que toman sus
    fechas de sus subtareas (`dates.py`): ya se ven ellas.
    """
    child, child_state = aliased(Tarea), aliased(EstadoTareaProyecto)

    return (
        statement.join(Proyecto, Proyecto.id == Tarea.proyecto_id)
        .join(EstadoTareaProyecto, EstadoTareaProyecto.id == Tarea.estado_id)
        .where(
            visible_projects_condition(user),
            Proyecto.fecha_archivado.is_(None),
            Proyecto.estado != ProjectState.CANCELADO.value,
            EstadoTareaProyecto.categoria != TaskCategory.CANCELADA.value,
            _start() <= last,
            _end() >= first,
            ~db.exists()
            .where(
                child.tarea_padre_id == Tarea.id,
                child_state.id == child.estado_id,
                child_state.categoria != TaskCategory.CANCELADA.value,
                _start(child).is_not(None),
            )
            .correlate(Tarea),
        )
    )


def _projects(user: User, first: date, last: date) -> list[Proyecto]:
    found = _between(db.select(Tarea.proyecto_id), user, first, last)

    return list(
        db.session.scalars(
            db.select(Proyecto)
            .where(Proyecto.id.in_(found))
            .order_by(func.lower(Proyecto.nombre), Proyecto.id)
        )
    )


def _tasks(
    user: User, first: date, last: date, layers: Layers, project_ids: list[int]
) -> list[Tarea]:
    """Primero las que empiezan antes y, el mismo día, las más largas: así las barras calzan."""
    milestone = func.coalesce(TipoTarea.codigo == MILESTONE_CODE, False)
    statement = (
        _between(db.select(Tarea), user, first, last)
        .outerjoin(TipoTarea, TipoTarea.id == Tarea.tipo_id)
        .where(Tarea.proyecto_id.in_(project_ids))
    )

    if not layers.tareas:
        statement = statement.where(milestone)

    if not layers.hitos:
        statement = statement.where(~milestone)

    if not layers.hechas:
        statement = statement.where(EstadoTareaProyecto.categoria != TaskCategory.HECHA.value)

    if layers.mias:
        statement = statement.where(assigned_to(user))

    return list(
        db.session.scalars(
            statement.options(
                contains_eager(Tarea.proyecto),
                contains_eager(Tarea.estado),
                contains_eager(Tarea.tipo),
                selectinload(Tarea.responsables_vigentes).joinedload(TareaResponsable.usuario),
            )
            .order_by(_start(), _end().desc(), Tarea.id)
            .limit(MAX_SHOWN + 1)
        )
    )


def _week(
    monday: date, tasks: Iterable[Tarea], span: Span, today: date, works, holidays: dict
) -> Week:
    days = [monday + timedelta(days=number) for number in range(7)]
    working = [works(day) for day in days]
    bars = [bar for task in tasks if (bar := _bar(task, days, working, today))]

    # Tras un feriado, una que sigue de antes puede quedar a la derecha de otra que empieza ese día.
    bars.sort(key=lambda bar: bar.column)

    if span.period == Period.MES:
        bars = _fitting(bars)

    more = Counter(column for bar in bars if bar.extra for column in bar.columns)

    return Week(
        [
            Day(
                day,
                working[number],
                holidays.get(day),
                outside=day not in span,
                today=day == today,
                more=more[number + 1],
            )
            for number, day in enumerate(days)
        ],
        bars,
    )


def _bar(task: Tarea, days: list[date], working: list[bool], today: date) -> Bar | None:
    """El trozo de esa semana. No se alarga sobre los días no laborales en que la tarea sigue, solo
    sobre los suyos: una que empieza o termina un sábado se ve el sábado."""
    start, end = task.fecha_inicio or task.fecha_fin, task.fecha_fin or task.fecha_inicio
    inside = [
        number
        for number, day in enumerate(days)
        if start <= day <= end and (working[number] or day in (start, end))
    ]

    if not inside:
        return None

    left, right = inside[0], inside[-1]

    return Bar(
        task,
        column=left + 1,
        days=right - left + 1,
        before=start < days[left],
        after=end > days[right],
        late=not task.terminada and task.fecha_fin is not None and task.fecha_fin < today,
    )


def _fitting(bars: list[Bar]) -> list[Bar]:
    """Marca las que no caben en el mes. Cada una va en la primera fila libre, como en el dibujo."""
    ends: list[int] = []
    rows = []

    for bar in bars:
        row = next((n for n, end in enumerate(ends) if end < bar.column), len(ends))
        ends[row : row + 1] = [bar.columns[-1]]
        rows.append(row)

    if len(ends) <= MONTH_ROWS:
        return bars

    # La última fila es para decir cuántas quedan.
    return [
        replace(bar, extra=row >= MONTH_ROWS - 1) for bar, row in zip(bars, rows, strict=True)
    ]
