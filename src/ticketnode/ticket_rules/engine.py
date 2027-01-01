"""Lo que hacen las reglas con un ticket que entra (docs/06, RN-293). El autor es «Sistema».

Se evalúan en orden. La asignación la hace solo la primera que cumple y asigna; los avisos, todas
las que cumplen. Lo que ya no se puede hacer (grupo o técnico inactivo) se omite: una regla nunca
impide crear un ticket. No hace commit."""

import logging

from ..extensions import db
from ..models import ReglaTicket, Ticket, TicketEvent
from ..models.regla_ticket import RuleTrigger
from ..models.transicion_estado import StateAction
from ..notifications.events import notify_assignment, notify_ticket_rule
from ..security import RoleCode, has_any_role
from ..system_actor import SystemActor
from ..tickets.assignment import add_assignment
from ..tickets.lifecycle import apply_derived_transition
from ..tickets.service import full_name, person_snapshot, record_ticket_event

logger = logging.getLogger(__name__)


def conditions(rule: ReglaTicket) -> list:
    """Lo que un ticket tiene que cumplir, para una consulta."""
    pairs = (
        (Ticket.categoria_id, rule.categoria_id),
        (Ticket.prioridad_id, rule.prioridad_id),
        (Ticket.ubicacion_id, rule.ubicacion_id),
    )

    return [column == value for column, value in pairs if value is not None]


def matches(rule: ReglaTicket, ticket: Ticket) -> bool:
    return all(
        getattr(ticket, name) == getattr(rule, name)
        for name in ("categoria_id", "prioridad_id", "ubicacion_id")
        if getattr(rule, name) is not None
    )


def can_be_assigned(technician) -> bool:
    return technician.is_active and has_any_role(technician, RoleCode.TECNICO)


def apply_ticket_rules(ticket: Ticket) -> None:
    rules = db.session.scalars(
        db.select(ReglaTicket)
        .where(ReglaTicket.encendida, ReglaTicket.disparador == RuleTrigger.AL_CREAR.value)
        .order_by(ReglaTicket.orden, ReglaTicket.id)
    )
    assigned = False

    for rule in rules:
        if not matches(rule, ticket):
            continue

        system = SystemActor(
            id=rule.usuario_creacion_id,
            name=f"La regla «{rule.nombre}»",
            context={"regla_id": rule.id},
        )

        if not assigned:
            assigned = _assign(ticket, rule, system)

        if rule.avisar_supervisores:
            notify_ticket_rule(ticket, system.name)


def _assign(ticket: Ticket, rule: ReglaTicket, system: SystemActor) -> bool:
    done = False
    group = rule.grupo

    # El grupo que ya traiga el ticket (un programado) manda sobre la regla.
    if group is not None and group.activo and ticket.grupo_id is None:
        ticket.grupo_id = group.id
        db.session.flush()
        record_ticket_event(
            ticket,
            TicketEvent.GRUPO_CAMBIADO,
            actor=None,
            detail=f"Grupo «{group.nombre}» asignado. {system.name}.",
            new_value={"grupo_id": group.id, "nombre": group.nombre},
            context=system.context,
        )
        done = True

    technician = rule.tecnico

    if technician is not None and can_be_assigned(technician):
        assignment = add_assignment(ticket, technician, system)
        record_ticket_event(
            ticket,
            TicketEvent.TECNICO_ASIGNADO,
            actor=None,
            detail=f"Técnico asignado: {full_name(technician)}. {system.name}.",
            new_value=person_snapshot(technician),
            context={"asignacion_id": assignment.id, **system.context},
        )
        apply_derived_transition(
            ticket, actor=None, action=StateAction.ASIGNAR, from_state_code="NUEVO"
        )
        notify_assignment(ticket, system, technician)
        done = True

    if not done and (group or technician):
        logger.warning("La regla %s no pudo asignar el ticket %s.", rule.id, ticket.public_id)

    return done
