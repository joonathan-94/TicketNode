"""La geometría de los gráficos de los sprints (docs/11, 41.1 sexies).

Se dibujan en el servidor. A lo ancho todo se mide en **porcentajes** y a lo alto en píxeles: así el
gráfico ocupa el ancho que haya sin achicar los textos, también en el celular y sin JavaScript.
`projects/sprint-charts.js` agrega la lectura de cada punto con el mouse o el teclado.
"""

from collections.abc import Callable
from dataclasses import dataclass
from decimal import ROUND_CEILING, Decimal

from ..formatting import format_number
from .sprint_metrics import DayProgress, SprintProgress, Velocity

HEIGHT = 200
# Aire sobre el valor más alto: caben la línea completa y la cifra de una columna.
HEADROOM = 18
MAX_X_LABELS = 6
MAX_Y_STEPS = 4
WEEKDAYS = ("lun", "mar", "mié", "jue", "vie", "sáb", "dom")


@dataclass(frozen=True)
class Line:
    """`key` decide su color y su trazo; `area`, si el espacio debajo se tiñe."""

    key: str
    name: str
    path: str
    area: str | None
    # Dónde termina: es el valor de ahora, que la leyenda dice con palabras.
    end: tuple[float, float]
    value: str


@dataclass(frozen=True)
class Column:
    """Un sprint: lo comprometido junto a lo terminado."""

    x: float
    planned: tuple[float, float]
    done: tuple[float, float]
    label: str


@dataclass(frozen=True)
class Layer:
    """Una de las franjas apiladas del flujo: su relleno y el trazo de su borde superior."""

    key: str
    name: str
    area: str
    edge: str
    value: str


@dataclass(frozen=True)
class Bar:
    """Una columna sola, con su cifra encima."""

    x: float
    y: float
    label: str


@dataclass(frozen=True)
class Chart:
    height: int
    y_ticks: list[tuple[float, str]]
    x_labels: list[tuple[float, str]]
    # Lo que se lee al pasar por cada punto: `x`, `title` y sus filas.
    points: list[dict]
    lines: list[Line] = ()
    # Los días en que no se trabaja: desde dónde y cuánto ocupan.
    rests: list[tuple[float, float]] = ()
    columns: list[Column] = ()
    average: float | None = None
    layers: list[Layer] = ()
    bars: list[Bar] = ()


def day_name(day) -> str:
    return f"{WEEKDAYS[day.weekday()]} {day:%d-%m}"


def left_chart(progress: SprintProgress) -> Chart:
    """Lo que falta al final de cada día, junto al ritmo parejo (*burndown*)."""
    lines = [("done", "Falta", lambda day: day.left, True)]

    if progress.days[0].ideal is not None:
        lines.append(("pace", "Ritmo parejo", lambda day: day.ideal, False))

    return _progress_chart(progress, lines)


def done_chart(progress: SprintProgress) -> Chart:
    """Lo terminado, junto al total del sprint (*burnup*)."""
    return _progress_chart(
        progress,
        [
            ("done", "Terminado", lambda day: day.done, True),
            ("total", "Total", lambda day: day.total, False),
        ],
    )


def _progress_chart(
    progress: SprintProgress, series: list[tuple[str, str, Callable[[DayProgress], Decimal], bool]]
) -> Chart:
    days = progress.days
    count = len(days) - 1
    reached = progress.reached
    y_of, ticks = scale(
        value for _, _, read, _ in series for day in days if (value := read(day)) is not None
    )

    def x_of(index: int) -> float:
        return round(100 * index / count, 3)

    lines = []

    for key, name, read, filled in series:
        spots = [
            (x_of(n), y_of(value)) for n, day in enumerate(days) if (value := read(day)) is not None
        ]
        path = "M " + " L ".join(f"{x} {y}" for x, y in spots)
        lines.append(
            Line(
                key,
                name,
                path,
                f"{path} L {spots[-1][0]} {HEIGHT} L {spots[0][0]} {HEIGHT} Z" if filled else None,
                spots[len(reached) - 1],
                short(read(progress.last)),
            )
        )

    every = -(-count // MAX_X_LABELS)

    return Chart(
        HEIGHT,
        ticks,
        # El nombre de un día va en el centro de su franja.
        [
            (round(100 * (n + 0.5) / count, 3), f"{day.day:%d-%m}")
            for n, day in enumerate(days[1:])
            if n % every == 0
        ],
        [
            {
                "x": x_of(n),
                "title": "Al iniciar" if day.day is None else day_name(day.day),
                "rows": [
                    {"key": key, "name": name, "value": short(read(day)), "y": y_of(read(day))}
                    for key, name, read, _filled in series
                ],
            }
            for n, day in enumerate(reached)
        ],
        lines=lines,
        rests=[(x_of(start), round(x_of(end) - x_of(start), 3)) for start, end in _rests(days)],
    )


def _rests(days: list[DayProgress]) -> list[tuple[int, int]]:
    """Las franjas de los días no laborales, juntando los que van seguidos."""
    found: list[tuple[int, int]] = []

    for index, day in enumerate(days[1:]):
        if day.works:
            continue

        if found and found[-1][1] == index:
            found[-1] = (found[-1][0], index + 1)
        else:
            found.append((index, index + 1))

    return found


def velocity_chart(velocity: Velocity) -> Chart:
    """Lo comprometido y lo terminado en cada sprint, con el promedio de los últimos."""
    sprints = velocity.sprints
    y_of, ticks = scale(value for s in sprints for value in (s.comprometido, s.completado))
    places = [round(100 * (n + 0.5) / len(sprints), 3) for n in range(len(sprints))]

    def bar(value: Decimal) -> tuple[float, float]:
        top = y_of(value)

        return top, round(HEIGHT - top, 1)

    return Chart(
        HEIGHT,
        ticks,
        [(x, f"{s.fecha_fin:%d-%m}") for x, s in zip(places, sprints, strict=True)],
        [
            {
                "x": x,
                "title": s.nombre,
                "rows": [
                    {"key": "total", "name": "Comprometido", "value": short(s.comprometido)},
                    {"key": "done", "name": "Terminado", "value": short(s.completado)},
                ],
            }
            for x, s in zip(places, sprints, strict=True)
        ],
        columns=[
            Column(x, bar(s.comprometido), bar(s.completado), short(s.completado))
            for x, s in zip(places, sprints, strict=True)
        ],
        average=None if velocity.average is None else y_of(velocity.average),
    )


def short(value: Decimal) -> str:
    """Con un decimal a lo más: «7,1»."""
    return format_number(round(Decimal(value), 1))


def scale(values) -> tuple[Callable[[Decimal], float], list[tuple[float, str]]]:
    """Cómo pasa un valor a su altura, y las marcas del eje, en números redondos."""
    largest = max(values, default=Decimal(0)) or Decimal(1)
    step = _step(largest)
    top = step * (largest / step).to_integral_value(ROUND_CEILING)

    def y_of(value: Decimal) -> float:
        return round(float(HEIGHT - (HEIGHT - HEADROOM) * value / top), 1)

    return y_of, [(y_of(step * n), format_number(step * n)) for n in range(int(top / step) + 1)]


def _step(largest: Decimal) -> Decimal:
    """El menor escalón redondo con el que el eje llega al valor más alto en pocas marcas."""
    unit = Decimal(1)

    while True:
        for factor in (1, 2, 5):
            if largest <= unit * factor * MAX_Y_STEPS:
                return unit * factor

        unit *= 10
