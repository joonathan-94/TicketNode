"""La geometría de la hoja de ruta de un portafolio (docs/11, 41.1 duodecies; docs/06, RN-242).

Se dibuja en el servidor y a lo ancho todo se mide en **porcentajes**, como los gráficos de los
sprints: ocupa el espacio que haya, también en el celular y sin JavaScript.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta

from ..models import Tarea
from ..tasks.calendar import MONTHS
from .portfolio_view import PortfolioProject

ONE_DAY = timedelta(days=1)

# Cuánto se muestra: todo, o unos meses desde el actual.
ALL = "todo"
PERIODS = {ALL: None, "3": 3, "6": 6, "12": 12}
PERIOD_LABELS = {
    ALL: "Todo",
    "3": "Próximos 3 meses",
    "6": "Próximos 6 meses",
    "12": "Próximos 12 meses",
}

# Con menos, un proyecto corto ocuparía todo el ancho y parecería largo.
MIN_MONTHS = 3
# Las divisiones que caben con su nombre también en el celular.
MAX_BANDS = 7
# Lo mínimo que mide una barra y lo que necesita el nombre de una división.
MIN_BAR = 0.8
MIN_LABEL = 9


@dataclass(frozen=True)
class Band:
    """Un mes, un trimestre o unos años: desde dónde, cuánto ocupa y su nombre."""

    x: float
    width: float
    label: str | None

    @property
    def middle(self) -> float:
        return round(self.x + self.width / 2, 3)


@dataclass(frozen=True)
class Mark:
    """Un hito. `kind` decide su color: cumplido, vencido o por cumplir."""

    x: float
    kind: str
    task: Tarea


@dataclass(frozen=True)
class Lane:
    """Un proyecto. `bar`, `done` y `tail` son dónde empieza y cuánto ocupa lo previsto, lo hecho y
    lo que se pasa de su término. Pueden salirse de los bordes: el dibujo las corta, y así se nota
    que siguen."""

    item: PortfolioProject
    bar: tuple[float, float] | None
    done: tuple[float, float] | None
    tail: tuple[float, float] | None
    marks: list[Mark]


@dataclass(frozen=True)
class Roadmap:
    start: date
    end: date
    bands: list[Band]
    # Dónde está hoy. None si queda fuera de lo que se muestra.
    today: float | None
    lanes: list[Lane]
    # Los que no caen en el período elegido y los que no tienen ninguna fecha.
    outside: list[PortfolioProject]
    undated: list[PortfolioProject]


def draw_roadmap(items: Iterable[PortfolioProject], today: date, period: str = ALL) -> Roadmap | None:
    """None si ningún proyecto tiene fechas."""
    items = list(items)
    dated = [item for item in items if item.start is not None]

    if not dated:
        return None

    months = PERIODS[period]

    if months is None:
        first, last = _reach(dated)
        start = first.replace(day=1)
        end = max(_add_months(last.replace(day=1), 1), _add_months(start, MIN_MONTHS))
    else:
        start = today.replace(day=1)
        end = _add_months(start, months)

    step = _step(_months_between(start, end))

    if months is None and step == 3:
        # Los trimestres, enteros.
        start = _add_months(start, -((start.month - 1) % 3))
        end = _add_months(end, -(end.month - 1) % 3)

    scale = _Scale(start, end)
    inside = [item for item in dated if scale.touches(item.start, item.until or item.end)]

    return Roadmap(
        start,
        end - ONE_DAY,
        _bands(scale, step),
        scale.x(today) if start <= today < end else None,
        [_lane(item, scale, today) for item in inside],
        outside=[item for item in dated if item not in inside],
        undated=[item for item in items if item.start is None],
    )


class _Scale:
    """Cómo pasa un día a su lugar entre `start` y `end`, que no se incluye."""

    def __init__(self, start: date, end: date) -> None:
        self.start, self.end = start, end
        self._days = (end - start).days

    def x(self, day: date) -> float:
        return round(100 * (day - self.start).days / self._days, 3)

    def touches(self, first: date, last: date) -> bool:
        return first < self.end and last >= self.start

    def span(self, first: date, last: date) -> tuple[float, float]:
        """Desde el comienzo del primer día hasta el final del último."""
        x = self.x(first)

        return x, round(self.x(last + ONE_DAY) - x, 3)


def _reach(items: list[PortfolioProject]) -> tuple[date, date]:
    """El primer y el último día de todo lo que se dibuja."""
    days = [
        day
        for item in items
        for day in (item.start, item.until or item.end, *(m.fecha_fin for m in item.milestones))
    ]

    return min(days), max(days)


def _lane(item: PortfolioProject, scale: _Scale, today: date) -> Lane:
    bar = done = tail = None

    if scale.touches(item.start, item.end):
        x, width = scale.span(item.start, item.end)
        # Una muy corta se alarga para que se vea, sin salirse por la derecha.
        bar = (x, width) if width >= MIN_BAR else (min(x, 100 - MIN_BAR), MIN_BAR)

        if item.counts and item.percent:
            done = bar[0], round(bar[1] * item.percent / 100, 3)

    if item.until is not None and scale.touches(item.end + ONE_DAY, item.until):
        tail = scale.span(item.end + ONE_DAY, item.until)

    return Lane(
        item,
        bar,
        done,
        tail,
        [
            Mark(scale.span(task.fecha_fin, task.fecha_fin)[0], _kind(task, today), task)
            for task in item.milestones
            if scale.touches(task.fecha_fin, task.fecha_fin)
        ],
    )


def _kind(task: Tarea, today: date) -> str:
    if task.terminada:
        return "done"

    return "late" if task.fecha_fin < today else "next"


# --- Las divisiones ---------------------------------------------------------------------------


def _step(months: int) -> int:
    """Cuántos meses abarca cada división: uno, un trimestre o uno o más años."""
    for step in (1, 3, 12):
        if months <= step * (MAX_BANDS - 1):
            return step

    return 12 * -(-months // (12 * (MAX_BANDS - 1)))


def _bands(scale: _Scale, step: int) -> list[Band]:
    # La primera puede haber empezado antes de lo que se muestra.
    first = scale.start.replace(month=1) if step >= 12 else scale.start
    first = _add_months(first, -((first.month - 1) % step)) if step == 3 else first
    found: list[Band] = []
    named = False

    while first < scale.end:
        following = _add_months(first, step)
        x = max(scale.x(first), 0)
        width = round(min(scale.x(following), 100) - x, 3)
        label = None

        if width >= MIN_LABEL:
            label = _label(first, step, with_year=not named or first.month == 1)
            named = True

        found.append(Band(x, width, label))
        first = following

    return found


def _label(first: date, step: int, *, with_year: bool) -> str:
    """«ene 2027», «T1 2027» o «2027». El año va en la primera y cada vez que cambia."""
    if step >= 12:
        return str(first.year)

    name = MONTHS[first.month - 1][:3] if step == 1 else f"T{(first.month - 1) // 3 + 1}"

    return f"{name} {first.year}" if with_year else name


def _add_months(day: date, months: int) -> date:
    """El primer día de un mes, `months` meses después."""
    count = day.year * 12 + day.month - 1 + months

    return date(count // 12, count % 12 + 1, 1)


def _months_between(start: date, end: date) -> int:
    return (end.year - start.year) * 12 + end.month - start.month
