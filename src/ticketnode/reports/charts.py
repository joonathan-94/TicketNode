"""Los gráficos y las comparaciones de los reportes (UI-012; docs/11, 41.1 sexdecies).

Sin librerías: las barras son HTML y las líneas, SVG dibujado en el servidor, con la misma forma
que los gráficos de los proyectos (`projects/sprint_charts.py`): se miden en porcentajes a lo
ancho, tienen una tabla equivalente y se leen con el mouse o el teclado. Aquí solo se calcula la
geometría y los textos; la plantilla los dibuja. Ningún gráfico compara personas.
"""

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from decimal import Decimal

from ..formatting import format_elapsed, percent_shares
from ..models.tone import Tone
from ..projects.sprint_charts import (
    HEADROOM,
    HEIGHT,
    MAX_X_LABELS,
    MAX_Y_STEPS,
    Chart,
    Column,
    Line,
    day_name,
    scale,
)
from .queries import Comparison, Compliance, Count, WeekRow
from .trends import HOUR_BLOCK, Arrivals, Flow

# Las barras de un estado o una prioridad llevan su tono, el mismo de su insignia
# (`models/tone.py`); las de una categoría, que no tiene tono, el azul de siempre.
DEFAULT_TONE = Tone.BLUE


@dataclass(frozen=True)
class Bar:
    """Una barra: su nombre, su cifra, su largo (relativo a la mayor del gráfico), qué parte es
    del total y cuánto cambió respecto del período anterior."""

    label: str
    count: Count
    percent: int
    tone: str
    share: int = 0
    change: int = 0


def bars(rows) -> list[Bar]:
    """Las barras de un desglose (`BreakdownRow` o `AgeRow`). La mayor ocupa todo el largo; una con
    tickets nunca queda invisible (al menos un 2 %)."""
    largest = max((row.count.value for row in rows), default=0)
    shares = percent_shares([row.count.value for row in rows])

    def percent(value: int) -> int:
        if value == 0:
            return 0

        return max(2, round(value * 100 / largest))

    return [
        Bar(
            row.label,
            row.count,
            percent(row.count.value),
            getattr(getattr(row, "item", None), "tono", None) or DEFAULT_TONE,
            share,
            getattr(row, "change", 0),
        )
        for row, share in zip(rows, shares, strict=True)
    ]


# --- Comparación con el período anterior ----------------------------------------------


def count_change(comparison: Comparison) -> str:
    """«+9 (+8 %) respecto del período anterior», «Igual que el período anterior» o, si
    antes no había nada, «Antes: 0»."""
    change = comparison.change

    if change == 0:
        return "Igual que el período anterior"

    if comparison.change_percent is None:
        return f"Antes: {comparison.previous.value}"

    return f"{change:+d} ({comparison.change_percent:+d} %) respecto del período anterior"


def time_change(current: float | None, previous: float | None) -> str:
    """Cuánto cambió un tiempo respecto del período anterior, en palabras."""
    if current is None or previous is None:
        return "Sin datos del período anterior" if current is not None else ""

    difference = round(current - previous)

    if abs(difference) < 60:
        return "Igual que el período anterior"

    sign = "+" if difference > 0 else "−"

    return f"{sign}{format_elapsed(abs(difference))} respecto del período anterior"


# Con menos casos que estos en el período anterior, un porcentaje o un promedio no se compara.
MIN_SAMPLE = 5
# Más allá, «+3600 %» se entiende peor que «+36».
MAX_PERCENT = 200


@dataclass(frozen=True)
class Delta:
    """Cuánto cambió una cifra: `text` es lo que se ve y `detail`, la frase completa. `tone` dice
    si el cambio es bueno, malo o ninguna de las dos cosas, y `icon`, hacia dónde fue."""

    text: str
    detail: str
    tone: str
    icon: str


def _delta(change: float, text: str, detail: str, good: str | None) -> Delta:
    if change == 0:
        return Delta("Sin cambios", detail, "neutral", "dash")

    direction = "up" if change > 0 else "down"
    tone = "neutral" if good is None else "good" if direction == good else "bad"

    return Delta(text, detail, tone, f"arrow-{direction}")


def count_delta(comparison: Comparison, good: str | None = None) -> Delta:
    """`good` dice qué dirección es buena («up» o «down»); None, ninguna: que entren más tickets
    no es ni bueno ni malo. Sin nada antes no hay porcentaje, así que se dice cuántos más."""
    percent = comparison.change_percent
    small = comparison.previous.value < MIN_SAMPLE
    text = f"{percent:+d} %" if not small and abs(percent) <= MAX_PERCENT else f"{comparison.change:+d}"

    # Con casi nada antes (una instalación nueva) no se sabe si mejoró o empeoró.
    return _delta(comparison.change, text, count_change(comparison), None if small else good)


def time_delta(current: float | None, previous: float | None, sample: int) -> Delta | None:
    """Para un tiempo, menos es mejor. None si falta uno de los dos o si el anterior salió de tan
    pocos casos (`sample`) que compararlos diría poco."""
    if current is None or previous is None or sample < MIN_SAMPLE:
        return None

    detail = time_change(current, previous)
    change = 0 if abs(round(current - previous)) < 60 else current - previous
    text = detail.removesuffix(" respecto del período anterior")

    return _delta(change, text, detail, "down")


def percent_delta(current: int | None, previous: int | None, sample: int) -> Delta | None:
    """Para un porcentaje de cumplimiento, en puntos: más es mejor. `sample`, como en un tiempo."""
    if current is None or previous is None or sample < MIN_SAMPLE:
        return None

    change = current - previous
    points = "punto" if abs(change) == 1 else "puntos"

    return _delta(
        change, f"{change:+d} {points}", f"{change:+d} {points} respecto del período anterior", "up"
    )


# --- Líneas ---------------------------------------------------------------------------

# Los escalones posibles de un eje de tiempo, en segundos: de 15 minutos a 4 semanas.
_STEPS = (
    15 * 60,
    30 * 60,
    3600,
    2 * 3600,
    3 * 3600,
    6 * 3600,
    12 * 3600,
    86400,
    2 * 86400,
    7 * 86400,
    14 * 86400,
    28 * 86400,
)


@dataclass(frozen=True)
class Series:
    """Los valores de una línea, uno por punto; None deja un hueco. `key` decide su color."""

    key: str
    name: str
    values: Sequence[float | None]
    filled: bool = False


def line_chart(
    titles: Sequence[str],
    labels: Sequence[str],
    series: Sequence[Series],
    *,
    show: Callable[[float], str] = str,
    axis: Callable | None = None,
) -> Chart | None:
    """Unas líneas sobre un mismo eje; None si ninguna tiene valores. `titles` son los nombres
    completos de los puntos y `labels`, los del eje; `show` escribe un valor y `axis` calcula el
    eje (por defecto, en números redondos)."""
    values = [value for item in series for value in item.values if value is not None]

    if not values:
        return None

    y_of, ticks = (axis or _round_axis)(values)
    count = len(titles)

    def x_of(index: int) -> float:
        return 50.0 if count == 1 else round(100 * index / (count - 1), 3)

    lines = []

    for item in series:
        runs = _runs([(x_of(n), y_of(v)) if v is not None else None for n, v in enumerate(item.values)])

        if not runs:
            continue

        # Un punto suelto se dibuja como un trazo sin largo: el extremo redondo lo hace visible.
        paths = ["M " + " L ".join(f"{x} {y}" for x, y in (run * 2 if len(run) == 1 else run)) for run in runs]
        last = next(v for v in reversed(item.values) if v is not None)
        lines.append(
            Line(
                item.key,
                item.name,
                " ".join(paths),
                " ".join(
                    f"{path} L {run[-1][0]} {HEIGHT} L {run[0][0]} {HEIGHT} Z"
                    for path, run in zip(paths, runs, strict=True)
                )
                if item.filled
                else None,
                runs[-1][-1],
                show(last),
            )
        )

    every = max(1, -(-count // MAX_X_LABELS))

    return Chart(
        HEIGHT,
        ticks,
        [(x_of(n), label) for n, label in enumerate(labels) if n % every == 0],
        [
            {
                "x": x_of(n),
                "title": title,
                "rows": [
                    {"key": item.key, "name": item.name, "value": show(item.values[n]), "y": y_of(item.values[n])}
                    for item in series
                    if item.values[n] is not None
                ],
            }
            for n, title in enumerate(titles)
        ],
        lines=lines,
    )


def _runs(spots: list) -> list[list]:
    """Los tramos seguidos de puntos, sin los huecos."""
    runs, current = [], []

    for spot in [*spots, None]:
        if spot is not None:
            current.append(spot)
        elif current:
            runs.append(current)
            current = []

    return runs


def _round_axis(values):
    y_of, ticks = scale(Decimal(value) for value in values)

    return (lambda value: y_of(Decimal(value))), ticks


def _place(value: float, top: float) -> float:
    return round(HEIGHT - (HEIGHT - HEADROOM) * value / top, 1)


def _percent_axis(_values):
    """De 0 a 100, siempre: un eje recortado haría ver enorme una diferencia de dos puntos."""
    return (lambda value: _place(value, 100)), [
        (_place(value, 100), f"{value} %") for value in (0, 25, 50, 75, 100)
    ]


def _time_axis(values):
    largest = max(values)
    step = next((s for s in _STEPS if largest <= s * MAX_Y_STEPS), None) or math.ceil(
        largest / MAX_Y_STEPS
    )
    top = step * max(1, math.ceil(largest / step))

    return (lambda value: _place(value, top)), [
        (_place(value, top), format_elapsed(value).replace(" min", " m") if value else "0")
        for value in range(0, top + 1, step)
    ]


def _span_name(first, last) -> str:
    return day_name(first) if first == last else f"{first:%d-%m} al {last:%d-%m}"


def _spans(rows) -> tuple[list[str], list[str]]:
    return [_span_name(row.first, row.last) for row in rows], [f"{row.first:%d-%m}" for row in rows]


def flow_chart(flow: Flow) -> Chart | None:
    """Los que entran y los que salen."""
    return line_chart(
        *_spans(flow.rows),
        [
            Series("created", "Creados", [row.created.value for row in flow.rows]),
            Series("resolved", "Resueltos", [row.resolved.value for row in flow.rows]),
        ],
    )


def tasks_chart(spans) -> Chart | None:
    """Las tareas creadas y terminadas de los proyectos."""
    return line_chart(
        *_spans(spans),
        [
            Series("created", "Creadas", [row.created for row in spans]),
            Series("resolved", "Terminadas", [row.finished for row in spans]),
        ],
    )


def pending_chart(flow: Flow) -> Chart | None:
    return line_chart(
        *_spans(flow.rows),
        [Series("done", "Sin resolver", [row.pending for row in flow.rows], filled=True)],
    )


def compliance_chart(weeks: list[WeekRow]) -> Chart | None:
    return line_chart(
        *_spans(weeks),
        [
            Series(
                "done",
                "Dentro de plazo",
                [week.compliance.percent if week.compliance else None for week in weeks],
                filled=True,
            )
        ],
        show=lambda value: f"{value} %",
        axis=_percent_axis,
    )


def resolution_chart(weeks: list[WeekRow]) -> Chart | None:
    """La media y la mediana del tiempo de resolución, semana a semana. Una semana sin resueltos
    deja un hueco en la línea: no hay un tiempo que dibujar."""
    return line_chart(
        *_spans(weeks),
        [
            Series("done", "Mediana", [week.resolution.median_seconds for week in weeks]),
            Series("total", "Media", [week.resolution.mean_seconds for week in weeks]),
        ],
        show=format_elapsed,
        axis=_time_axis,
    )


def columns_chart(
    titles: Sequence[str], labels: Sequence[str], first: tuple[str, Sequence[int]], second: tuple[str, Sequence[int]]
) -> Chart | None:
    """Dos columnas por grupo: `first` en azul y `second` en gris."""
    values = [*first[1], *second[1]]

    if not any(values):
        return None

    y_of, ticks = _round_axis(values)
    places = [round(100 * (n + 0.5) / len(titles), 3) for n in range(len(titles))]

    def bar(value: int) -> tuple[float, float]:
        return y_of(value), round(HEIGHT - y_of(value), 1)

    return Chart(
        HEIGHT,
        ticks,
        list(zip(places, labels, strict=True)),
        [
            {
                "x": x,
                "title": title,
                "rows": [
                    {"key": "done", "name": first[0], "value": str(first[1][n])},
                    {"key": "total", "name": second[0], "value": str(second[1][n])},
                ],
            }
            for n, (x, title) in enumerate(zip(places, titles, strict=True))
        ],
        columns=[
            Column(x, bar(second[1][n]), bar(first[1][n]), str(first[1][n] or ""))
            for n, x in enumerate(places)
        ],
    )


SPARK_WIDTH, SPARK_HEIGHT = 100, 28


def sparkline(values: Sequence[float | None]) -> str | None:
    """El trazo de una tendencia, para una tarjeta: sin eje ni cifras, solo la forma. None con
    menos de tres puntos, que no muestran ninguna."""
    known = [value for value in values if value is not None]

    if len(known) < 3 or max(known) == min(known):
        return None

    low, high = min(known), max(known)
    spots = [
        (
            round(SPARK_WIDTH * n / (len(values) - 1), 1),
            round(SPARK_HEIGHT - 3 - (SPARK_HEIGHT - 6) * (value - low) / (high - low), 1),
        )
        if value is not None
        else None
        for n, value in enumerate(values)
    ]

    return " ".join("M " + " L ".join(f"{x} {y}" for x, y in run) for run in _runs(spots) if len(run) > 1)


# --- Cumplimiento y horas de llegada ----------------------------------------------------


def compliance_tone(compliance: Compliance) -> str:
    """El color de la barra: verde desde 90 %, ámbar desde 75 % y rojo por debajo. La cifra va
    siempre al lado: el color solo ayuda a encontrarla."""
    percent = compliance.percent or 0

    return Tone.GREEN if percent >= 90 else Tone.AMBER if percent >= 75 else Tone.RED


WEEKDAY_NAMES = ("Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo")
HEAT_STEPS = 5


def block_name(block: int) -> str:
    start = block * HOUR_BLOCK

    return f"{start:02d} a {start + HOUR_BLOCK:02d} h"


def heat_level(value: int, largest: int) -> int:
    """De 0 (ninguno) a 5 (el máximo): qué tan intenso se pinta un tramo."""
    return 0 if value == 0 else max(1, math.ceil(HEAT_STEPS * value / largest))


def arrival_rows(arrivals: Arrivals) -> list[tuple[str, list[tuple[int, int]]]]:
    """Cada día con sus tramos: (cifra, intensidad)."""
    return [
        (name, [(value, heat_level(value, arrivals.largest)) for value in row])
        for name, row in zip(WEEKDAY_NAMES, arrivals.grid, strict=True)
    ]
