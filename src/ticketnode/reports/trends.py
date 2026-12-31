"""Lo que muestra si el servicio mejora o empeora (EVO-39; docs/06, RN-258 a RN-260).

- **Flujo:** los creados y los resueltos de cada día (períodos de hasta 31 días) o de cada
  semana, con las definiciones de `queries.py`.
- **Sin resolver:** los tickets en trabajo al terminar cada tramo. Se reconstruye con las fechas
  de cada ticket: creado y todavía sin resolver ni cerrar en ese momento. Uno reabierto perdió su
  resolución, así que cuenta como pendiente también en los días en que estuvo resuelto. El último
  punto, si el período llega hasta hoy, es el total de los tickets en trabajo.
- **Antigüedad:** hace cuánto se crearon los que hoy siguen en trabajo. No depende del período.
- **Primera respuesta:** el primer comentario público del personal en los creados del período.
  Llegó a tiempo si no pasó del vencimiento de primera respuesta de su SLA; si todavía no hay
  respuesta y ese vencimiento pasó, es tardía. Es lo que dice `sla/evaluation.py` de cada ticket.
- **Horas de llegada:** los creados del período por día de la semana y tramo de dos horas, en la
  hora local.

El número de consultas es fijo: una por bloque.
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta

from sqlalchemy import Date, and_, cast, func, literal, null, or_, select, union_all
from sqlalchemy.dialects.postgresql import distinct_on

from ..dashboard.requester import local_today
from ..extensions import db
from ..formatting import app_zone, start_of_local_day
from ..models import Comment, Estado, PeriodoSla, Role, Ticket, User
from ..models.comment import CommentType
from ..security import STAFF_ROLES, can_view_reports
from ..sla import periods as sla_periods
from ..tickets.queries import listing_conditions, local_days_conditions
from .queries import (
    Compliance,
    Count,
    Duration,
    Period,
    ReportFilters,
    _Columns,
    _float,
)

# Hasta aquí el flujo se ve día a día; más largo, por semana.
MAX_DAILY = 31
# Las edades de lo que sigue en trabajo, en días cumplidos: (desde, hasta).
AGES = ((0, 2), (3, 7), (8, 14), (15, 30), (31, None))
HOUR_BLOCK = 2


@dataclass(frozen=True)
class FlowRow:
    first: date
    last: date
    created: Count
    resolved: Count
    # Los que quedaban en trabajo al terminar el tramo.
    pending: int


@dataclass(frozen=True)
class Flow:
    rows: list[FlowRow]
    daily: bool
    # Los que había en trabajo al empezar el período.
    pending_before: int

    @property
    def pending(self) -> int:
        return self.rows[-1].pending


@dataclass(frozen=True)
class AgeRow:
    label: str
    count: Count
    # Los de más de 30 días piden atención.
    old: bool


@dataclass(frozen=True)
class FirstResponse:
    """`answered` son los que ya la tienen; `on_time` y `late` solo cuentan los que tienen un
    objetivo de primera respuesta."""

    answered: int
    median_seconds: float | None
    on_time: int
    late: int

    @property
    def percent(self) -> int | None:
        total = self.on_time + self.late

        if total == 0:
            return None

        exact = self.on_time * 100 / total

        return min(99, max(1, round(exact))) if 0 < exact < 100 else int(exact)


@dataclass(frozen=True)
class Arrivals:
    """`grid[día][tramo]`: los creados cada día de la semana (0 es lunes) en cada tramo."""

    grid: list[list[int]]

    @property
    def largest(self) -> int:
        return max(max(row) for row in self.grid)

    @property
    def peak(self) -> tuple[int, int] | None:
        """El día y el tramo con más tickets; None si no hubo ninguno."""
        if self.largest == 0:
            return None

        return next(
            (day, block)
            for day, row in enumerate(self.grid)
            for block, value in enumerate(row)
            if value == self.largest
        )


@dataclass(frozen=True)
class Trends:
    flow: Flow
    pending: Count
    ages: list[AgeRow]
    response: FirstResponse
    response_before: FirstResponse
    arrivals: Arrivals


def build_trends(user, filters: ReportFilters, now: datetime | None = None) -> Trends:
    """Las tendencias de `filters`, ya corregidos por `build_report` (su `Report.filters`)."""
    if not can_view_reports(user):
        raise PermissionError("Solo el personal puede ver los reportes.")

    now = now or sla_periods.current_time()
    ages, pending = _ages(user, filters, now)
    response, before = _first_responses(user, filters, now)

    return Trends(
        flow=build_flow(user, filters, now),
        pending=pending,
        ages=ages,
        response=response,
        response_before=before,
        arrivals=_arrivals(user, filters, now),
    )


# --- Flujo y pendientes ------------------------------------------------------------------


def _day(column):
    return cast(func.timezone(getattr(app_zone(), "key", "UTC"), column), Date)


def build_flow(user, filters: ReportFilters, now: datetime) -> Flow:
    """El flujo del período en una sola consulta: los creados, los resueltos y los terminados de
    cada día, y cuántos había en trabajo al empezar."""
    period = filters.period
    base = listing_conditions(user, filters.listing(), now)
    # Cuándo dejó de estar en trabajo: al resolverse, o al cerrarse sin haberse resuelto.
    ended = func.coalesce(Ticket.fecha_resolucion, Ticket.fecha_cierre)
    start = start_of_local_day(period.first)

    def per_day(name: str, column):
        day = _day(column)

        return (
            select(literal(name).label("kind"), day.label("day"), func.count(Ticket.id).label("n"))
            .where(*local_days_conditions(column, period.first, period.last), *base)
            .group_by(day)
        )

    found = {"created": {}, "resolved": {}, "ended": {}}
    before = 0

    for kind, day, total in db.session.execute(
        union_all(
            per_day("created", Ticket.fecha_creacion),
            per_day("resolved", Ticket.fecha_resolucion),
            per_day("ended", ended),
            select(literal("before"), cast(null(), Date), func.count(Ticket.id)).where(
                Ticket.fecha_creacion < start, or_(ended.is_(None), ended >= start), *base
            ),
        )
    ):
        if kind == "before":
            before = total
        else:
            found[kind][day] = total

    daily = period.days <= MAX_DAILY
    rows, pending = [], before

    for span in _spans(period, daily):
        days = [span.first + timedelta(days=n) for n in range(span.days)]
        created, resolved, finished = (
            sum(found[kind].get(day, 0) for day in days) for kind in ("created", "resolved", "ended")
        )
        pending += created - finished
        rows.append(
            FlowRow(
                span.first,
                span.last,
                Count(created, filters.created(span)),
                Count(resolved, filters.resolved(span)),
                pending,
            )
        )

    return Flow(rows, daily, before)


@dataclass(frozen=True)
class Service:
    """Lo que el dashboard dice del último mes: el tiempo de resolución y el cumplimiento."""

    resolution: Duration
    resolution_before: Duration
    # None con el SLA apagado.
    compliance: Compliance | None
    compliance_before: Compliance | None


def build_service(user, filters: ReportFilters, now: datetime) -> Service:
    """Las mismas cifras del reporte, solo estas, en una consulta."""
    enabled = sla_periods.sla_enabled()
    before = filters.period.previous()
    columns = _Columns(user, now, filters.listing())
    columns.duration("now", filters.resolved())
    columns.duration("before", filters.resolved(before))

    if enabled:
        columns.compliance("sla", filters)
        columns.compliance("sla_before", filters, before)

    row = db.session.execute(
        select(*columns.columns)
        .select_from(Ticket)
        .join(Estado, Estado.id == Ticket.estado_id)
        .where(
            *local_days_conditions(Ticket.fecha_resolucion, before.first, filters.period.last),
            *columns.where(),
        )
    ).one()

    return Service(
        columns.read_duration(row, "now"),
        columns.read_duration(row, "before"),
        columns.read_compliance(row, "sla") if enabled else None,
        columns.read_compliance(row, "sla_before") if enabled else None,
    )


def _spans(period: Period, daily: bool) -> list[Period]:
    """Los días, o las semanas de lunes a domingo recortadas al período."""
    spans, first = [], period.first

    while first <= period.last:
        last = first if daily else min(first + timedelta(days=6 - first.weekday()), period.last)
        spans.append(Period(first, last))
        first = last + timedelta(days=1)

    return spans


# --- Antigüedad --------------------------------------------------------------------------


def _age_label(first: int, last: int | None) -> str:
    return f"Más de {first - 1} días" if last is None else f"{first} a {last} días"


def _ages(user, filters: ReportFilters, now) -> tuple[list[AgeRow], Count]:
    today = local_today(now)
    columns = _Columns(user, now, filters.listing(active_only=True))
    columns.count("total", filters.listing(active_only=True))

    for index, (first, last) in enumerate(AGES):
        columns.count(
            f"age_{index}",
            filters.listing(
                active_only=True,
                created_from=None if last is None else today - timedelta(days=last),
                created_to=today - timedelta(days=first),
            ),
        )

    row = db.session.execute(
        select(*columns.columns)
        .select_from(Ticket)
        .join(Estado, Estado.id == Ticket.estado_id)
        .where(*columns.where())
    ).one()

    return [
        AgeRow(_age_label(first, last), columns.read_count(row, f"age_{index}"), last is None)
        for index, (first, last) in enumerate(AGES)
    ], columns.read_count(row, "total")


# --- Primera respuesta -------------------------------------------------------------------


def _first_responses(user, filters: ReportFilters, now) -> tuple[FirstResponse, FirstResponse]:
    """La primera respuesta de los creados en el período y en el anterior, en una consulta."""
    period, before = filters.period, filters.period.previous()
    created = (
        select(
            Ticket.id,
            Ticket.fecha_creacion,
            (Ticket.fecha_creacion >= start_of_local_day(period.first)).label("current"),
        )
        .where(
            *local_days_conditions(Ticket.fecha_creacion, before.first, period.last),
            *listing_conditions(user, filters.listing(), now),
        )
        .cte("created")
    )
    answered = (
        select(Comment.ticket_id, func.min(Comment.fecha_creacion).label("at"))
        .join(created, created.c.id == Comment.ticket_id)
        .join(User, User.id == Comment.autor_usuario_id)
        .join(Role, Role.id == User.rol_id)
        .where(
            Comment.tipo == CommentType.PUBLICO.value,
            Comment.activo.is_(True),
            Role.codigo.in_([role.value for role in STAFF_ROLES]),
        )
        .group_by(Comment.ticket_id)
        .subquery()
    )
    # El vencimiento que rige es el del último período, como en la evaluación de cada ticket.
    due = (
        select(PeriodoSla.ticket_id, PeriodoSla.fecha_vencimiento_respuesta.label("at"))
        .join(created, created.c.id == PeriodoSla.ticket_id)
        .ext(distinct_on(PeriodoSla.ticket_id))
        .order_by(PeriodoSla.ticket_id, PeriodoSla.fecha_inicio.desc(), PeriodoSla.id.desc())
        .subquery()
    )
    seconds = func.extract("epoch", answered.c.at - created.c.fecha_creacion)
    enabled = sla_periods.sla_enabled()

    rows = {
        row.current: row
        for row in db.session.execute(
            select(
                created.c.current,
                func.count(answered.c.at).label("answered"),
                func.percentile_cont(0.5).within_group(seconds).label("median"),
                func.count().filter(answered.c.at <= due.c.at).label("on_time"),
                func.count()
                .filter(
                    or_(
                        answered.c.at > due.c.at,
                        and_(answered.c.at.is_(None), due.c.at <= now),
                    )
                )
                .label("late"),
            )
            .select_from(created)
            .outerjoin(answered, answered.c.ticket_id == created.c.id)
            .outerjoin(due, due.c.ticket_id == created.c.id)
            .group_by(created.c.current)
        )
    }

    def read(current: bool) -> FirstResponse:
        row = rows.get(current)

        if row is None:
            return FirstResponse(0, None, 0, 0)

        return FirstResponse(
            row.answered,
            _float(row.median),
            row.on_time if enabled else 0,
            row.late if enabled else 0,
        )

    return read(True), read(False)


# --- Horas de llegada --------------------------------------------------------------------


def _arrivals(user, filters: ReportFilters, now) -> Arrivals:
    local = func.timezone(getattr(app_zone(), "key", "UTC"), Ticket.fecha_creacion)
    # Agrupar por el nombre de la columna: repetir la expresión la ataría con otros parámetros.
    weekday = func.extract("isodow", local).label("weekday")
    hour = func.extract("hour", local).label("hour")
    grid = [[0] * (24 // HOUR_BLOCK) for _ in range(7)]

    for row in db.session.execute(
        select(weekday, hour, func.count(Ticket.id).label("n"))
        .where(*listing_conditions(user, filters.created(), now))
        .group_by("weekday", "hour")
    ):
        grid[int(row.weekday) - 1][int(row.hour) // HOUR_BLOCK] += row.n

    return Arrivals(grid)
