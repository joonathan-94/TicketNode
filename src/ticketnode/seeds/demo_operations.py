"""Tickets programados, tiempo anotado (`v2.6.0`), reglas y reparto (`v2.7.0`) de la
demostración. Los carga `seed-demo-tickets`."""

from datetime import UTC, datetime

from ..extensions import db
from ..formatting import local_day
from ..models import (
    Categoria,
    Estado,
    FormularioRequerimiento,
    Grupo,
    Prioridad,
    RegistroTiempo,
    ReglaTicket,
    Role,
    Ticket,
    TicketRecurrente,
    TicketTechnician,
    User,
)
from ..models.regla_ticket import RuleTrigger
from ..recurring_tickets.service import save_recurring
from ..security import RoleCode
from ..ticket_rules.service import save_rule, switch_rule
from ..tickets.request_forms import save_form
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


def seed_demo_rules() -> int:
    """Dos reglas encendidas y el reparto automático de «Soporte Redes». Si ya hay alguna regla
    no hace nada. Hace commit."""
    if db.session.scalar(db.select(ReglaTicket.id).limit(1)) is not None:
        return 0

    actor = db.session.scalar(
        db.select(User)
        .join(Role)
        .where(Role.codigo == RoleCode.SUPERVISOR, User.activo)
        .order_by(User.username)
        .limit(1)
    )
    network = db.session.scalar(
        db.select(Categoria).where(Categoria.nombre == "Redes", Categoria.activo)
    )
    group = db.session.scalar(
        db.select(Grupo).where(Grupo.nombre == "Soporte Redes", Grupo.activo)
    )
    waiting = db.session.scalar(db.select(Estado).where(Estado.codigo == "EN_ESPERA"))

    if actor is None or network is None or group is None:
        return 0

    group.reparto_automatico = True
    rules = (
        (
            RuleTrigger.AL_CREAR,
            {"nombre": "Redes a Soporte Redes", "categoria_id": str(network.id),
             "grupo_id": str(group.id)},
        ),
        (
            RuleTrigger.TIEMPO_EN_ESTADO,
            {"nombre": "En espera hace tres días", "estado_id": str(waiting.id), "horas": "27",
             "avisar_solicitantes": "y"},
        ),
    )

    for number, (trigger, raw) in enumerate(rules, start=1):
        rule = save_rule(None, raw | {"orden": str(number * 10)}, actor=actor, trigger=trigger)
        switch_rule(rule, True, actor=actor)

    db.session.commit()

    return len(rules)


# Nombre, categoría, descripción y preguntas (texto, tipo, obligatoria, opciones).
DEMO_FORMS = (
    (
        "Cuenta para una persona nueva",
        "Accesos",
        "Para que pueda trabajar desde su primer día.",
        (
            ("Nombre de la persona", "TEXTO", True, ""),
            ("Fecha de ingreso", "FECHA", True, ""),
            ("Área", "LISTA", True, "Administración\nOperaciones\nVentas"),
            ("¿Necesita correo?", "SI_NO", True, ""),
        ),
    ),
    (
        "Solicitud de un periférico",
        "Hardware",
        "Teclado, mouse, monitor u otro accesorio.",
        (
            ("Qué necesitas", "LISTA", True, "Teclado\nMouse\nMonitor\nAudífonos\nOtro"),
            ("¿Reemplaza a uno que falla?", "SI_NO", False, ""),
            ("Para qué lo usarás", "TEXTO", False, ""),
        ),
    ),
)


def seed_demo_forms() -> int:
    """Los formularios de requerimientos. Si ya hay alguno no hace nada. Hace commit."""
    if db.session.scalar(db.select(FormularioRequerimiento.id).limit(1)) is not None:
        return 0

    actor = db.session.scalar(
        db.select(User)
        .join(Role)
        .where(Role.codigo == RoleCode.ADMINISTRADOR, User.activo)
        .order_by(User.username)
        .limit(1)
    )
    categories = {
        category.nombre: category
        for category in db.session.scalars(db.select(Categoria).where(Categoria.activo))
    }
    # Si falta la categoría de un formulario, cualquier otra activa sirve para verlo.
    fallback = min(categories.values(), key=lambda item: item.id, default=None)
    created = 0

    if actor is None or fallback is None:
        return 0

    for name, category, description, questions in DEMO_FORMS:
        rows = [
            {"etiqueta": label, "tipo": kind, "obligatorio": required, "opciones": options}
            for label, kind, required, options in questions
        ]
        save_form(
            None,
            name=name,
            description=description,
            category_id=categories.get(category, fallback).id,
            rows=rows,
            actor=actor,
        )
        created += 1

    db.session.commit()

    return created

