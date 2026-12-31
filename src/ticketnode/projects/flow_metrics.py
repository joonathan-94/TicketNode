"""Las métricas de flujo de un proyecto (docs/06, RN-221 a RN-224).

Cuánto tarda una tarjeta desde que se empieza, cuánto desde que se pide y cuántas hay en cada etapa
día a día. Nada se guarda: sale del historial, por la categoría de cada estado, así que renombrar
una columna no cambia los números. Son datos del equipo: aquí no aparece quién hizo cada cosa.

Los tiempos se cuentan en **días laborales** y el primer día cuenta: lo que se empieza y se termina
el mismo día tomó uno.
"""

from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from math import ceil

from ..extensions import db
from ..formatting import local_day
from ..models import (
    EstadoTareaProyecto,
    ProjectEvent,
    ProjectHistory,
    Proyecto,
    Tarea,
    TaskCategory,
    TipoTarea,
)
from ..models.tipo_tarea import MILESTONE_CODE
from ..tasks.views import is_card, project_tasks
from ..tasks.workdays import Workdays
from .sprint_metrics import category_names

# Los períodos que se ofrecen, en días corridos hasta hoy.
PERIODS = (30, 90, 180)
DEFAULT_PERIOD = 90
# Con menos tareas terminadas, «85 de cada 100» no dice nada.
MIN_FOR_USUAL = 5
# Cuántas tareas en curso se muestran, de la más antigua a la más nueva.
SHOWN_RUNNING = 10

# Hasta qué día laboral llega cada tramo del gráfico de los tiempos; el último no termina.
CYCLE_GROUPS = (1, 2, 3, 5, 10, 20)

WAITING, RUNNING, DONE = "waiting", "running", "done"
_STAGES = {
    TaskCategory.SIN_EMPEZAR: WAITING,
    TaskCategory.POR_HACER: WAITING,
    TaskCategory.EN_CURSO: RUNNING,
    TaskCategory.HECHA: DONE,
}


@dataclass
class _Card:
    category: str
    # Por dónde pasó, en orden: cuándo y a qué categoría. El primero es cuando se creó.
    steps: list[tuple[datetime, str]] = field(default_factory=list)

    @property
    def started(self) -> datetime | None:
        """La primera vez que alguien la empezó: volver atrás no reinicia la cuenta."""
        return next((when for when, category in self.steps if category == TaskCategory.EN_CURSO), None)

    @property
    def finished(self) -> datetime | None:
        """Cuándo se terminó. Si se reabrió, cuenta la última vez; sin terminar, None."""
        found = None

        for when, category in reversed(self.steps):
            if category != TaskCategory.HECHA:
                break

            found = when

        return found


@dataclass(frozen=True)
class FlowDay:
    """Cuántas tarjetas había en cada etapa al terminar el día. Las hechas, desde que empezó el
    período."""

    day: date
    waiting: int
    running: int
    done: int


@dataclass(frozen=True)
class Durations:
    """Lo que tardaron las terminadas, de menor a mayor, en días laborales."""

    days: list[int]

    def within(self, percent: int) -> int | None:
        """En cuántos días o menos se terminó ese porcentaje de ellas."""
        return self.days[ceil(len(self.days) * percent / 100) - 1] if self.days else None

    @property
    def half(self) -> int | None:
        return self.within(50)

    @property
    def usual(self) -> int | None:
        """El tiempo que casi ninguna pasa, o None si son muy pocas para saberlo."""
        return self.within(85) if len(self.days) >= MIN_FOR_USUAL else None

    @property
    def groups(self) -> list[tuple[int, int | None, int]]:
        """Cuántas hay en cada tramo: desde qué día, hasta cuál y cuántas."""
        starts = [1, *(limit + 1 for limit in CYCLE_GROUPS)]

        return [
            (start, limit, sum(start <= n and (limit is None or n <= limit) for n in self.days))
            for start, limit in zip(starts, [*CYCLE_GROUPS, None], strict=True)
        ]


@dataclass(frozen=True)
class RunningTask:
    """Una tarea en curso: cuánto lleva desde que se empezó y cuánto en su columna."""

    task: Tarea
    days: int
    in_state: int
    # Si ya lleva más de lo que tarda casi cualquiera de las terminadas.
    slow: bool


@dataclass(frozen=True)
class Flow:
    days: list[FlowDay]
    # De *En curso* a *Hecha*.
    cycle: Durations
    # Desde que se creó.
    delivery: Durations
    finished: int
    running: list[RunningTask]
    running_total: int
    slow_total: int

    @property
    def per_week(self) -> float | None:
        """Cuántas se terminan por semana, o None si todavía no pasan dos."""
        length = len(self.days)

        return self.finished * 7 / length if self.finished and length >= 14 else None

    @property
    def skipped(self) -> int:
        """Las que pasaron directo a *Hecha*: no tienen tiempo de ciclo."""
        return self.finished - len(self.cycle.days)


def project_flow(
    project: Proyecto, period: int, *, today: date, workdays: Workdays
) -> Flow | None:
    """El flujo de los últimos `period` días; None si el proyecto no tiene ninguna tarjeta."""
    cards = _load_cards(project)

    if not cards:
        return None

    # Un proyecto terminado se mide hasta el día en que terminó.
    last = min(today, project.fecha_fin_real or today)
    created = min(local_day(card.steps[0][0]) for card in cards.values())
    first = min(last, max(created, last - timedelta(days=period - 1)))
    cycle, delivery = [], []

    for card in cards.values():
        if (finished := card.finished) is None or not first <= (day := local_day(finished)) <= last:
            continue

        delivery.append(days_since(card.steps[0][0], day, workdays))

        if card.started is not None:
            cycle.append(days_since(card.started, day, workdays))

    cycle = Durations(sorted(cycle))
    ages = {
        task_id: days_since(card.started, last, workdays)
        for task_id, card in cards.items()
        if card.category == TaskCategory.EN_CURSO
    }
    slow = {task_id for task_id, days in ages.items() if cycle.usual and days > cycle.usual}

    return Flow(
        _count_days(cards.values(), first, last),
        cycle,
        Durations(sorted(delivery)),
        len(delivery),
        _oldest(cards, ages, slow, last, workdays),
        len(ages),
        len(slow),
    )


def days_since(moment: datetime, day: date, workdays: Workdays) -> int:
    """Los días laborales desde ese momento hasta ese día, contando los dos. Uno, como mínimo:
    también se trabaja un sábado."""
    return max(1, workdays.length(min(local_day(moment), day), day))


def _load_cards(project: Proyecto) -> dict[int, _Card]:
    """Las tarjetas del proyecto con su historia. Una tarea con subtareas no es una (lo son las
    suyas) y un hito es una fecha, no un trabajo."""
    cards = {}
    created = {}

    for task_id, category, moment in db.session.execute(
        project_tasks(project, Tarea.id, EstadoTareaProyecto.categoria, Tarea.fecha_creacion)
        .outerjoin(TipoTarea, TipoTarea.id == Tarea.tipo_id)
        .where(TipoTarea.codigo.is_distinct_from(MILESTONE_CODE), is_card())
    ):
        cards[task_id] = _Card(category)
        created[task_id] = moment

    if not cards:
        return cards

    names: dict[str, str] | None = None
    birth = ProjectEvent.TAREA_CREADA

    for task_id, moment, event, category, name in db.session.execute(
        db.select(
            ProjectHistory.tarea_id,
            ProjectHistory.fecha_hora,
            ProjectHistory.tipo_evento,
            ProjectHistory.contexto["categoria"].astext,
            ProjectHistory.valor_nuevo["estado"].astext,
        )
        .where(
            ProjectHistory.proyecto_id == project.id,
            ProjectHistory.tipo_evento.in_([birth, ProjectEvent.TAREA_ESTADO_CAMBIADO]),
        )
        .order_by(ProjectHistory.fecha_hora, ProjectHistory.id)
    ):
        if (card := cards.get(task_id)) is None:
            continue

        if category is None:
            # Un cambio anterior a `v2.2.0` no guardaba la categoría: se busca por el nombre.
            if names is None:
                names = category_names(project.id)

            category = names.get(
                name, TaskCategory.POR_HACER if event == birth else TaskCategory.EN_CURSO
            )

        card.steps.append((moment, category))

    for task_id, card in cards.items():
        if not card.steps:
            card.steps.append((created[task_id], card.category))
        elif card.steps[-1][1] != card.category:
            # Manda dónde está ahora.
            card.steps[-1] = (card.steps[-1][0], card.category)

    return cards


def _count_days(cards: Iterable[_Card], first: date, last: date) -> list[FlowDay]:
    """Cuántas había en cada etapa al terminar cada día, sumando lo que entró y salió de cada una."""
    length = (last - first).days + 1
    moved = defaultdict(lambda: [0] * length)

    for card in cards:
        stage = None

        for moment, category in card.steps:
            index = (local_day(moment) - first).days

            if index >= length:
                break

            target = _STAGES.get(category)

            if index < 0 and target == DONE:
                # Se terminó antes del período: no se cuenta.
                target = None

            for key, change in ((stage, -1), (target, 1)):
                if key is not None:
                    moved[key][max(0, index)] += change

            stage = target

    totals = Counter()
    days = []

    for index in range(length):
        for stage in (WAITING, RUNNING, DONE):
            totals[stage] += moved[stage][index]

        days.append(FlowDay(first + timedelta(days=index), **{
            stage: totals[stage] for stage in (WAITING, RUNNING, DONE)
        }))

    return days


def _oldest(
    cards: dict[int, _Card], ages: dict[int, int], slow: set[int], last: date, workdays: Workdays
) -> list[RunningTask]:
    shown = sorted(ages, key=lambda task_id: (cards[task_id].started, task_id))[:SHOWN_RUNNING]
    tasks = {
        task.id: task
        for task in db.session.scalars(
            db.select(Tarea).where(Tarea.id.in_(shown)).options(db.joinedload(Tarea.estado))
        )
    }

    return [
        RunningTask(
            tasks[task_id],
            ages[task_id],
            days_since(cards[task_id].steps[-1][0], last, workdays),
            task_id in slow,
        )
        for task_id in shown
        if task_id in tasks
    ]
