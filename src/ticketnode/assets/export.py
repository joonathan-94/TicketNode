"""La exportación del inventario (RF-099 a RF-101; docs/06, RN-180): los activos del listado, con
sus filtros, y lo que hace falta para decidir sobre ellos: quién los tiene, qué edad tienen, qué se
les vence y cuánto fallan."""

from datetime import date

from sqlalchemy import func

from ..exports import Mark, Table
from ..extensions import db
from ..formatting import local_day
from ..models import Activo
from .lifecycle import AssetCycle, cycles_of
from .queries import AssetFilters, assets_statement

CHUNK = 500

HEADERS = (
    "Código",
    "Tipo",
    "Marca",
    "Modelo",
    "Número de serie",
    "Condición",
    "En servicio",
    "Asignado a",
    "Usuario",
    "Asignado desde",
    "Ubicación",
    "Entrega",
    "Antigüedad (años)",
    "Vida útil (meses)",
    "Fin de vida útil",
    "Fin de garantía",
    "Revisar reemplazo",
    "Motivo",
    "Tickets",
    "Tickets en 12 meses",
    "Días entre tickets",
    "Sistema operativo",
    "Procesador",
    "Memoria",
    "Dirección IP",
    "Fecha de baja",
)

NOTES = (
    ("Revisar reemplazo", "Cumplió su vida útil o acumuló los tickets que fijó el Administrador en los últimos 12 meses."),
    ("Tickets", "Los que tienen este equipo unido, sin contar los cerrados como duplicados."),
    ("Días entre tickets", "Cuánto pasa, en promedio, entre un ticket y el siguiente. Hace falta más de uno."),
)

_MARKS = {"Revisar reemplazo": {"Sí": Mark.WARN}, "Condición": {"Extraviado": Mark.BAD, "En reparación": Mark.WARN}}


def count_assets(filters: AssetFilters, *, today: date) -> int:
    return db.session.scalar(
        db.select(func.count()).select_from(
            assets_statement(filters, today=today)
            .with_only_columns(Activo.id)
            .order_by(None)
            .subquery()
        )
    )


def asset_table(filters: AssetFilters, *, today: date) -> Table:
    return Table("Activos", HEADERS, _rows(filters, today), marks=_MARKS)


def _rows(filters: AssetFilters, today: date):
    statement = assets_statement(filters, today=today)
    offset = 0

    while assets := list(db.session.scalars(statement.limit(CHUNK).offset(offset))):
        cycles = cycles_of(assets, today)

        for asset in assets:
            yield _row(asset, cycles[asset.id], today)

        offset += CHUNK


def _row(asset: Activo, cycle: AssetCycle, today: date) -> list:
    current = asset.asignacion_vigente
    person = current.usuario if current else None
    reasons = [
        text
        for active, text in (
            (cycle.life_over, "Cumplió su vida útil"),
            (cycle.many_tickets, f"{cycle.recent_tickets} tickets en 12 meses"),
        )
        if active
    ]

    return [
        asset.codigo,
        asset.tipo_nombre,
        asset.marca,
        asset.modelo,
        asset.numero_serie,
        asset.estado_nombre,
        asset.activo,
        f"{person.nombre} {person.apellido}" if person else None,
        person.username if person else None,
        local_day(current.fecha_inicio) if current else None,
        asset.ubicacion.nombre if asset.ubicacion else None,
        asset.fecha_entrega,
        round((today - asset.fecha_entrega).days / 365.25, 1) if asset.fecha_entrega else None,
        asset.vida_util_meses,
        asset.fin_vida_util,
        asset.fecha_fin_garantia,
        "Sí" if cycle.needs_review else "No",
        " y ".join(reasons) or None,
        cycle.tickets,
        cycle.recent_tickets,
        cycle.days_between,
        asset.sistema_operativo,
        asset.procesador,
        asset.memoria,
        asset.direccion_ip,
        local_day(asset.fecha_baja) if asset.fecha_baja else None,
    ]
