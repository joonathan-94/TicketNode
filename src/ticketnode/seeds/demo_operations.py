"""Tickets programados y tiempo anotado de la demostración (`v2.6.0`). Los carga
`seed-demo-tickets`."""

from datetime import UTC, datetime

from ..extensions import db
from ..formatting import local_day
from ..models import (
    Categoria,
    Estado,
    Prioridad,
    RegistroTiempo,
    Role,
    Ticket,
    TicketRecurrente,
    TicketTechnician,
    User,
)
from ..recurring_tickets.service import save_recurring
from ..security import RoleCode
from ..tickets.time_entries import log_time

# Título, descripción y cadencia.
DEMO_RECURRING = (
    (
        "Probar una restauración del respaldo",
        "Restaurar el último respaldo en el equipo de pruebas y anotar cuánto tardó.",
        {"frecuencia": "MENSUAL", "cada": "1", "dia_mes": "1"},
    ),
    (
        "Revisar tóner y papel de las impresoras",
        "Recorrer las impresoras de cada piso y reponer lo que falte.",
        {"frecuencia": "SEMANAL", "cada": "1", "dias_semana": [1]},
    ),
)

DEMO_TIME = ((45, "Diagnóstico en el puesto"), (20, "Llamada con quien lo pidió"), (30, "Solución y pruebas"))


def seed_demo_recurring() -> int:
    """Crea los que falten, por título, a nombre de un Supervisor. Hace commit."""
    actor = db.session.scalar(
        db.select(User)
        .join(Role)
        .where(Role.codigo == RoleCode.SUPERVISOR, User.activo)
        .order_by(User.username)
        .limit(1)
    )
    # La de equipos si está; si no, la primera propia.
    category = db.session.scalar(
        db.select(Categoria)
        .where(Categoria.activo, Categoria.codigo.is_(None))
        .order_by((Categoria.nombre == "Hardware").desc(), Categoria.orden)
        .limit(1)
    )
    priority = db.session.scalar(db.select(Prioridad).where(Prioridad.codigo == "MEDIA"))

    if actor is None or category is None:
        return 0

    existing = set(db.session.scalars(db.select(TicketRecurrente.titulo)))
    created = 0

    for title, description, cadence in DEMO_RECURRING:
        if title in existing:
            continue

        raw = {
            "titulo": title,
            "descripcion": description,
            "categoria_id": str(category.id),
            "prioridad_id": str(priority.id),
            "fecha_inicio": local_day(datetime.now(UTC)).isoformat(),
        }
        save_recurring(None, raw | cadence, actor=actor)
        created += 1

    db.session.commit()

    return created


def seed_demo_time() -> int:
    """Un registro en cada ticket sin cerrar que tenga técnico, a su nombre. Si ya hay alguno
    anotado no hace nada. Hace commit."""
    if db.session.scalar(db.select(RegistroTiempo.id).limit(1)) is not None:
        return 0

    rows = db.session.execute(
        db.select(Ticket, User)
        .join(TicketTechnician, TicketTechnician.ticket_id == Ticket.id)
        .join(User, User.id == TicketTechnician.tecnico_id)
        .join(Estado, Estado.id == Ticket.estado_id)
        .where(
            TicketTechnician.fecha_desasignacion.is_(None),
            Ticket.activo,
            Estado.codigo != "CERRADO",
            User.activo,
        )
        .order_by(Ticket.id, User.id)
    ).all()
    today = local_day(datetime.now(UTC)).isoformat()

    for number, (ticket, technician) in enumerate(rows):
        minutes, note = DEMO_TIME[number % len(DEMO_TIME)]
        log_time(ticket, actor=technician, minutes=str(minutes), day=today, note=note)

    db.session.commit()

    return len(rows)
