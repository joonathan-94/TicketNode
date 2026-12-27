"""La geometría de los gráficos de flujo (docs/11, 41.1 octies). Como los de los sprints, se dibujan
en el servidor y se leen con `projects/sprint-charts.js`."""

from decimal import Decimal

from .flow_metrics import DONE, RUNNING, WAITING, Durations, Flow, FlowDay
from .sprint_charts import HEIGHT, MAX_X_LABELS, Bar, Chart, Layer, day_name, scale

# De arriba hacia abajo: así se leen el gráfico, su leyenda y su tabla.
STAGE_NAMES = {WAITING: "Por empezar", RUNNING: "En curso", DONE: "Hechas en el período"}


def flow_chart(flow: Flow) -> Chart | None:
    """Las tres etapas una sobre otra, día a día (*diagrama de flujo acumulado*). None con un solo
    día: todavía no hay nada que comparar."""
    days = flow.days
    count = len(days) - 1

    if not count:
        return None

    y_of, ticks = scale(Decimal(day.waiting + day.running + day.done) for day in days)
    names = list(STAGE_NAMES)

    def x_of(index: float) -> float:
        return round(100 * index / count, 3)

    def top(day: FlowDay, stage: str) -> float:
        """La altura a la que llega una etapa: ella y las que tiene debajo."""
        below = names[names.index(stage) :]

        return y_of(Decimal(sum(getattr(day, name) for name in below)))

    edges = {
        stage: [(x_of(n), top(day, stage)) for n, day in enumerate(days)] for stage in names
    }
    layers = []

    for number, stage in enumerate(names):
        upper = edges[stage]
        floor = edges[names[number + 1]] if stage != DONE else [(0, HEIGHT), (100, HEIGHT)]
        line = " L ".join(f"{x} {y}" for x, y in upper)
        base = " L ".join(f"{x} {y}" for x, y in reversed(floor))
        layers.append(
            Layer(
                stage,
                STAGE_NAMES[stage],
                f"M {line} L {base} Z",
                f"M {line}",
                str(getattr(days[-1], stage)),
            )
        )

    labels = min(MAX_X_LABELS, -(-count // 2))

    return Chart(
        HEIGHT,
        ticks,
        # Repartidas, sin tocar las orillas.
        [
            (x_of(index), f"{days[index].day:%d-%m}")
            for n in range(labels)
            for index in [int(count * (n + 0.5) / labels)]
        ],
        [
            {
                "x": x_of(n),
                "title": day_name(day.day),
                "rows": [
                    {
                        "key": stage,
                        "name": STAGE_NAMES[stage],
                        "value": str(getattr(day, stage)),
                        "y": edges[stage][n][1],
                    }
                    for stage in names
                ],
            }
            for n, day in enumerate(days)
        ],
        layers=layers,
    )


def weekly(days: list[FlowDay]) -> list[FlowDay]:
    """Los días de la tabla, del último al primero: todos si caben en un mes; si no, uno por
    semana."""
    return days[::-1] if len(days) <= 31 else days[::-7]


def cycle_chart(durations: Durations) -> Chart | None:
    """Cuántas tareas tardaron un día, dos, tres...; None si no se terminó ninguna."""
    if not durations.days:
        return None

    groups = durations.groups
    y_of, ticks = scale(Decimal(amount) for _start, _end, amount in groups)
    places = [round(100 * (n + 0.5) / len(groups), 3) for n in range(len(groups))]

    return Chart(
        HEIGHT,
        ticks,
        [
            (x, group_name(start, end, brief=True))
            for x, (start, end, _amount) in zip(places, groups, strict=True)
        ],
        [
            {
                "x": x,
                "title": group_name(start, end),
                "rows": [
                    {
                        "key": "done",
                        "name": "tarea" if amount == 1 else "tareas",
                        "value": str(amount),
                    }
                ],
            }
            for x, (start, end, amount) in zip(places, groups, strict=True)
        ],
        bars=[
            Bar(x, y_of(Decimal(amount)), str(amount) if amount else "")
            for x, (_start, _end, amount) in zip(places, groups, strict=True)
        ],
    )


def group_name(start: int, end: int | None, *, brief: bool = False) -> str:
    """«4 a 5 días»; en el eje, «4-5»."""
    if end is None:
        return f"+{start - 1}" if brief else f"Más de {start - 1} días"

    if start == end:
        return str(start) if brief else f"{start} {'día' if start == 1 else 'días'}"

    return f"{start}-{end}" if brief else f"{start} a {end} días"
