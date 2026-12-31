"""«Lo que conviene mirar»: las conclusiones de un reporte, en frases (docs/06, RN-261).

Cada una sale de una regla fija sobre cifras que ya están en el reporte: no hay nada que adivinar
ni un modelo que las invente. Los umbrales evitan alarmar por casos sueltos: con pocos tickets, un
cambio grande en porcentaje no significa nada. Ninguna habla de una persona.
"""

from dataclasses import dataclass

from ..formatting import format_elapsed
from .charts import WEEKDAY_NAMES, block_name
from .queries import Count, Report
from .trends import Trends

MAX_FINDINGS = 4
# Con menos casos que estos, un porcentaje no se comenta.
MIN_SAMPLE = 10
SLA_POINTS = 5
GROWTH_TICKETS = 3
GROWTH_PERCENT = 25
SHARE_PERCENT = 40

BAD, WARN, GOOD, INFO = "bad", "warn", "good", "info"
ICONS = {
    BAD: "exclamation-triangle-fill",
    WARN: "exclamation-circle-fill",
    GOOD: "check-circle-fill",
    INFO: "info-circle-fill",
}


@dataclass(frozen=True)
class Finding:
    level: str
    text: str
    # El listado que lo explica, si lo hay.
    count: Count | None = None

    @property
    def icon(self) -> str:
        return ICONS[self.level]


def _tickets(count: int) -> str:
    return "1 ticket" if count == 1 else f"{count} tickets"


def find_insights(report: Report, trends: Trends) -> list[Finding]:
    """Hasta cuatro, con lo que pide atención primero."""
    found = [
        finding
        for finding in (
            _pending(trends),
            _compliance(report),
            _old(trends),
            _response(trends),
            _growth(report),
            _resolution(report),
            _concentration(report),
            _peak(trends),
        )
        if finding is not None
    ]
    order = [BAD, WARN, GOOD, INFO]

    return sorted(found, key=lambda finding: order.index(finding.level))[:MAX_FINDINGS]


def _pending(trends: Trends) -> Finding | None:
    flow = trends.flow
    change = flow.pending - flow.pending_before

    if abs(change) < GROWTH_TICKETS:
        return None

    if change > 0:
        return Finding(
            WARN,
            f"Entró más trabajo del que se terminó: hay {_tickets(flow.pending)} sin resolver, "
            f"{change} más que al empezar el período.",
        )

    return Finding(
        GOOD,
        f"Se terminó más trabajo del que entró: hay {_tickets(flow.pending)} sin resolver, "
        f"{-change} menos que al empezar el período.",
    )


def _compliance(report: Report) -> Finding | None:
    current, before = report.compliance, report.compliance_before

    if current is None or min(current.total, before.total) < MIN_SAMPLE:
        return None

    change = current.percent - before.percent

    if abs(change) < SLA_POINTS:
        return None

    text = f"El cumplimiento del SLA {'subió' if change > 0 else 'bajó'} {abs(change)} puntos, a {current.percent} %."

    if change > 0:
        return Finding(GOOD, text)

    return Finding(BAD, text, current.missed)


def _old(trends: Trends) -> Finding | None:
    count = next(row.count for row in trends.ages if row.old)

    if not count.value:
        return None

    verb = "lleva" if count.value == 1 else "llevan"

    return Finding(WARN, f"{_tickets(count.value).capitalize()} {verb} más de 30 días sin resolverse.", count)


def _response(trends: Trends) -> Finding | None:
    response = trends.response
    total = response.on_time + response.late

    if total < MIN_SAMPLE or response.late * 100 < GROWTH_PERCENT * total:
        return None

    return Finding(
        WARN,
        f"{response.late} de {total} tickets recibieron tarde su primera respuesta, o todavía la esperan fuera de plazo.",
    )


def _growth(report: Report) -> Finding | None:
    """La categoría que más creció, si el salto es claro."""
    row = max(report.by_category, key=lambda item: item.change, default=None)

    # Sin tickets antes no hay con qué comparar: todas habrían «crecido».
    if row is None or not report.created.previous.value:
        return None

    if row.change < GROWTH_TICKETS or row.change * 100 < GROWTH_PERCENT * row.previous:
        return None

    return Finding(
        INFO,
        f"«{row.label}» es la categoría que más creció: {_tickets(row.count.value)}, {row.change} más que en el período anterior.",
        row.count,
    )


def _resolution(report: Report) -> Finding | None:
    current, before = report.resolution.current, report.resolution.previous

    if min(current.resolved.value, before.resolved.value) < MIN_SAMPLE:
        return None

    change = current.median_seconds - before.median_seconds

    if abs(change) * 100 < GROWTH_PERCENT * before.median_seconds:
        return None

    slower = change > 0

    return Finding(
        WARN if slower else GOOD,
        f"Resolver un ticket toma {'más' if slower else 'menos'} que antes: la mediana pasó de "
        f"{format_elapsed(before.median_seconds)} a {format_elapsed(current.median_seconds)}.",
        current.resolved if slower else None,
    )


def _concentration(report: Report) -> Finding | None:
    """Un lugar que pide casi todo el soporte: ahí rinde más una mejora de fondo."""
    total = sum(row.count.value for row in report.by_location)
    places = [row for row in report.by_location if row.item is not None]

    if total < MIN_SAMPLE or len(places) < 2:
        return None

    row = places[0]
    share = round(row.count.value * 100 / total)

    return (
        Finding(INFO, f"El {share} % de los tickets viene de «{row.label}».", row.count)
        if share >= SHARE_PERCENT
        else None
    )


def _peak(trends: Trends) -> Finding | None:
    peak = trends.arrivals.peak

    if peak is None or trends.arrivals.largest < GROWTH_TICKETS:
        return None

    day, block = peak

    return Finding(
        INFO,
        f"El momento con más tickets es el {WEEKDAY_NAMES[day].lower()}, de {block_name(block)}: "
        f"entraron {trends.arrivals.largest} en el período.",
    )
