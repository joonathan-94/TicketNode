"""El reporte de activos: qué hay, en qué estado está y qué habrá que renovar (docs/06, RN-262).

Responde lo que se pregunta al preparar una compra: cuántos equipos hay y cuántos están sin usar,
qué edad tienen, qué garantías y vidas útiles terminan en los próximos doce meses, y qué equipos y
modelos fallan más.

- **El inventario** es el de hoy: los activos en servicio. No depende del período.
- **Las fallas** son los tickets creados en el período con ese equipo unido, sin los duplicados: la
  misma cuenta de «revisar reemplazo» (`assets/lifecycle.py`).
- **Fallas por equipo de un modelo:** sus tickets del período repartidos entre las unidades en
  servicio. Un modelo con muchas unidades suma más tickets sin ser peor; por unidad se compara.

Cada cifra del inventario enlaza con el listado de activos y es su total.
"""

from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta

from sqlalchemy import and_, func, select

from ..assets.lifecycle import (
    CYCLE_REVIEW,
    CYCLE_WARRANTY,
    counted_tickets,
    cycle_condition,
    life_end,
    watched,
)
from ..assets.queries import ASSIGNED, AVAILABLE, AssetFilters
from ..extensions import db
from ..formatting import local_day
from ..models import Activo, ActivoAsignacion, Ticket, TicketAsset, Ubicacion
from ..models.activo import (
    ASSET_CONDITION_LABELS,
    ASSET_TYPE_LABELS,
    AssetCondition,
    AssetType,
)
from ..security import can_view_reports
from ..sla import periods as sla_periods
from ..tickets.queries import local_days_conditions
from .queries import Period

TOP = 10
QUARTERS = 4
# La edad de un equipo desde su entrega, en años cumplidos: (desde, hasta).
AGES = ((0, 1), (1, 2), (2, 3), (3, 4), (4, None))
MONTHS = ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic")


@dataclass(frozen=True)
class AssetReportFilters:
    period: Period
    kind: str = ""
    location_id: int | None = None

    def listing(self, **extra) -> AssetFilters:
        return replace(AssetFilters(kind=self.kind, location_id=self.location_id), **extra)


@dataclass(frozen=True)
class AssetCount:
    """Una cifra del inventario y, si existe, el listado de activos que la explica."""

    value: int
    listing: AssetFilters | None = None

    @property
    def params(self) -> dict | None:
        return None if self.listing is None else self.listing.params()


@dataclass(frozen=True)
class AssetRow:
    """Una barra de un desglose (`charts.bars` la dibuja)."""

    label: str
    count: AssetCount


@dataclass(frozen=True)
class Quarter:
    """Tres meses desde hoy: cuántas garantías y cuántas vidas útiles terminan."""

    first: date
    last: date
    warranties: int
    lives: int

    @property
    def label(self) -> str:
        return f"{MONTHS[self.first.month - 1]} a {MONTHS[self.last.month - 1]}"


@dataclass(frozen=True)
class FailingAsset:
    asset: Activo
    tickets: int


@dataclass(frozen=True)
class FailingModel:
    kind: str
    brand: str
    model: str
    units: int
    tickets: int

    @property
    def per_unit(self) -> float:
        return self.tickets / self.units


@dataclass(frozen=True)
class AssetReport:
    filters: AssetReportFilters
    now: datetime
    in_service: AssetCount
    assigned: AssetCount
    available: AssetCount
    in_repair: AssetCount
    review: AssetCount
    warranty_due: AssetCount
    life_over: int
    tickets: int
    tickets_before: int
    by_type: list[AssetRow]
    by_condition: list[AssetRow]
    by_location: list[AssetRow]
    by_age: list[AssetRow]
    quarters: list[Quarter]
    failing: list[FailingAsset]
    models: list[FailingModel]

    @property
    def use_percent(self) -> int | None:
        """Qué parte de los equipos en servicio tiene alguien."""
        total = self.in_service.value

        return round(self.assigned.value * 100 / total) if total else None


def build_asset_report(user, filters: AssetReportFilters, now: datetime | None = None) -> AssetReport:
    if not can_view_reports(user):
        raise PermissionError("Solo el personal puede ver los reportes.")

    now = now or sla_periods.current_time()
    today = local_day(now)
    scope = _scope(filters)
    current, before = _tickets(filters, scope)

    return AssetReport(
        filters=filters,
        now=now,
        **_figures(filters, scope, today),
        tickets=current,
        tickets_before=before,
        **_breakdowns(filters, scope),
        by_age=_ages(scope, today),
        quarters=_quarters(scope, today),
        failing=_failing(filters, scope),
        models=_models(filters, scope),
    )


def _scope(filters: AssetReportFilters) -> list:
    """Los activos en servicio que cumplen los filtros."""
    conditions = [Activo.activo.is_(True)]

    if filters.kind:
        conditions.append(Activo.tipo == filters.kind)

    if filters.location_id is not None:
        conditions.append(Activo.ubicacion_id == filters.location_id)

    return conditions


def _figures(filters: AssetReportFilters, scope: list, today: date) -> dict:
    """Las cifras del inventario, en una sola consulta."""
    operative = AssetCondition.OPERATIVO.value
    repair = AssetCondition.EN_REPARACION.value
    taken = ActivoAsignacion.id.is_not(None)
    figures = {
        "in_service": (None, filters.listing()),
        "assigned": (taken, filters.listing(assignment=ASSIGNED)),
        "available": (
            and_(~taken, Activo.estado == operative),
            filters.listing(assignment=AVAILABLE, condition=operative),
        ),
        "in_repair": (Activo.estado == repair, filters.listing(condition=repair)),
        "review": (cycle_condition(CYCLE_REVIEW, today), filters.listing(cycle=CYCLE_REVIEW)),
        "warranty_due": (
            cycle_condition(CYCLE_WARRANTY, today),
            filters.listing(cycle=CYCLE_WARRANTY),
        ),
    }
    columns = [
        (func.count(Activo.id) if condition is None else func.count(Activo.id).filter(condition)).label(name)
        for name, (condition, _listing) in figures.items()
    ]
    over = func.count(Activo.id).filter(watched(), life_end() <= today).label("life_over")
    row = db.session.execute(
        select(*columns, over).select_from(Activo).outerjoin(Activo.asignacion_vigente).where(*scope)
    ).one()

    return {
        **{name: AssetCount(getattr(row, name), listing) for name, (_, listing) in figures.items()},
        "life_over": row.life_over,
    }


def asset_alerts(today: date) -> tuple[AssetCount, AssetCount]:
    """Los que conviene reemplazar y los que tienen la garantía por vencer, para el dashboard."""
    filters = AssetReportFilters(Period(today, today))
    row = db.session.execute(
        select(
            func.count(Activo.id).filter(cycle_condition(CYCLE_REVIEW, today)),
            func.count(Activo.id).filter(cycle_condition(CYCLE_WARRANTY, today)),
        ).where(*_scope(filters))
    ).one()

    return (
        AssetCount(row[0], filters.listing(cycle=CYCLE_REVIEW)),
        AssetCount(row[1], filters.listing(cycle=CYCLE_WARRANTY)),
    )


def _breakdowns(filters: AssetReportFilters, scope: list) -> dict:
    kinds, conditions, locations = {}, {}, {}

    for row in db.session.execute(
        select(
            Activo.tipo,
            Activo.estado,
            Activo.ubicacion_id,
            func.grouping(Activo.tipo, Activo.estado, Activo.ubicacion_id).label("others"),
            func.count(Activo.id).label("n"),
        )
        .where(*scope)
        .group_by(func.grouping_sets(Activo.tipo, Activo.estado, Activo.ubicacion_id))
    ):
        if row.others == 0b011:
            kinds[row.tipo] = row.n
        elif row.others == 0b101:
            conditions[row.estado] = row.n
        else:
            locations[row.ubicacion_id] = row.n

    names = dict(
        db.session.execute(
            select(Ubicacion.id, Ubicacion.nombre).where(
                Ubicacion.id.in_([key for key in locations if key is not None])
            )
        ).all()
    )

    def by_count(rows: list[AssetRow]) -> list[AssetRow]:
        return sorted(rows, key=lambda row: (-row.count.value, row.label.lower()))

    placed = by_count(
        [
            AssetRow(names[key], AssetCount(n, filters.listing(location_id=key)))
            for key, n in locations.items()
            if key is not None
        ]
    )

    if None in locations:
        placed.append(AssetRow("Sin ubicación", AssetCount(locations[None])))

    return {
        "by_type": by_count(
            [
                AssetRow(ASSET_TYPE_LABELS[AssetType(key)], AssetCount(n, filters.listing(kind=key)))
                for key, n in kinds.items()
            ]
        ),
        "by_condition": [
            AssetRow(label, AssetCount(conditions.get(key, 0), filters.listing(condition=key.value)))
            for key, label in ASSET_CONDITION_LABELS.items()
        ],
        "by_location": placed,
    }


def _ages(scope: list, today: date) -> list[AssetRow]:
    years = func.extract("year", func.age(today, Activo.fecha_entrega))
    columns = [
        func.count(Activo.id)
        .filter(years >= first, *([years < last] if last is not None else []))
        .label(f"age_{index}")
        for index, (first, last) in enumerate(AGES)
    ]
    row = db.session.execute(
        select(*columns, func.count(Activo.id).filter(Activo.fecha_entrega.is_(None)).label("unknown"))
        .where(*scope)
    ).one()

    def label(first: int, last: int | None) -> str:
        if first == 0:
            return "Menos de un año"

        return f"Más de {first} años" if last is None else f"{first} a {last} años"

    rows = [AssetRow(label(*AGES[n]), AssetCount(row[n])) for n in range(len(AGES))]

    return [*rows, AssetRow("Sin fecha de entrega", AssetCount(row.unknown))] if row.unknown else rows


def _first_of_month_after(day: date, months: int) -> date:
    years, month = divmod(day.month - 1 + months, 12)

    return date(day.year + years, month + 1, 1)


def _quarters(scope: list, today: date) -> list[Quarter]:
    """Los próximos doce meses, de a tres: el mes en curso cuenta desde hoy. Sin los extraviados."""
    month = today.replace(day=1)
    spans = [
        (
            max(today, _first_of_month_after(month, 3 * n)),
            _first_of_month_after(month, 3 * (n + 1)) - timedelta(days=1),
        )
        for n in range(QUARTERS)
    ]
    columns = [
        func.count(Activo.id).filter(column.between(first, last))
        for first, last in spans
        for column in (Activo.fecha_fin_garantia, life_end())
    ]
    row = db.session.execute(select(*columns).where(*scope, watched())).one()

    return [
        Quarter(first, last, row[2 * n], row[2 * n + 1]) for n, (first, last) in enumerate(spans)
    ]


# --- Fallas ------------------------------------------------------------------------------


def _in(period: Period):
    return and_(*local_days_conditions(Ticket.fecha_creacion, period.first, period.last))


def _failures(scope: list):
    return counted_tickets().join(Activo, Activo.id == TicketAsset.activo_id).where(*scope)


def _tickets(filters: AssetReportFilters, scope: list) -> tuple[int, int]:
    """Cuántos tickets del período, y del anterior, tienen un equipo en servicio."""
    before = filters.period.previous()
    row = db.session.execute(
        _failures(scope).with_only_columns(
            func.count(Ticket.id.distinct()).filter(_in(filters.period)),
            func.count(Ticket.id.distinct()).filter(_in(before)),
        )
    ).one()

    return row[0], row[1]


def _failing(filters: AssetReportFilters, scope: list) -> list[FailingAsset]:
    total = func.count(TicketAsset.id)
    found = dict(
        db.session.execute(
            _failures(scope)
            .where(_in(filters.period))
            .with_only_columns(Activo.id, total)
            .group_by(Activo.id)
            .order_by(total.desc(), func.lower(Activo.codigo))
            .limit(TOP)
        ).all()
    )

    if not found:
        return []

    assets = {
        asset.id: asset
        for asset in db.session.scalars(
            select(Activo)
            .where(Activo.id.in_(found))
            .options(db.joinedload(Activo.ubicacion))
        )
    }

    return [FailingAsset(assets[asset_id], n) for asset_id, n in found.items()]


def _models(filters: AssetReportFilters, scope: list) -> list[FailingModel]:
    """Los modelos con más tickets por equipo. Solo los que tienen marca y modelo escritos."""
    failures = (
        _failures(scope)
        .where(_in(filters.period))
        .with_only_columns(Activo.id.label("asset_id"), func.count(TicketAsset.id).label("n"))
        .group_by(Activo.id)
        .subquery()
    )
    units, tickets = func.count(Activo.id), func.sum(failures.c.n)
    rows = db.session.execute(
        select(Activo.tipo, Activo.marca, Activo.modelo, units, tickets)
        .outerjoin(failures, failures.c.asset_id == Activo.id)
        .where(*scope, Activo.marca.is_not(None), Activo.modelo.is_not(None))
        .group_by(Activo.tipo, Activo.marca, Activo.modelo)
        .having(tickets > 0)
        .order_by((tickets / units).desc(), tickets.desc(), Activo.marca, Activo.modelo)
        .limit(TOP)
    )

    return [
        FailingModel(ASSET_TYPE_LABELS[AssetType(kind)], brand, model, n, int(total))
        for kind, brand, model, n, total in rows
    ]
