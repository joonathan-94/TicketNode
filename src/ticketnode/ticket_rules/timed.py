"""Las reglas por tiempo (docs/06, RN-294): avisan de un ticket que lleva demasiado en un estado.

El tiempo es laboral y se cuenta desde que el ticket entró en ese estado. Cada regla avisa una
sola vez por estancia, y nunca de lo que ya había pasado el plazo cuando se encendió. No cambian
nada del ticket. No hace commit."""

from datetime import datetime, timedelta

from ..extensions import db
from ..models import ReglaTicket, Ticket, TicketEvent, TicketHistory
from ..models.regla_ticket import RuleTrigger
from ..notifications.events import notify_rule_reminder
from ..sla.work_calendar import resolve_work_calendar
from ..tickets.service import record_ticket_event
from ..tickets.versioning import lock_ticket
from .engine import conditions


def entered_state():
    """Cuándo entró cada ticket en el estado que tiene, como columna de una consulta."""
    latest = (
        db.select(db.func.max(TicketHistory.fecha_hora))
        .where(
            TicketHistory.ticket_id == Ticket.id,
            TicketHistory.estado_nuevo_id == Ticket.estado_id,
        )
        .correlate(Ticket)
        .scalar_subquery()
    )

    return db.func.coalesce(latest, Ticket.fecha_creacion)


def _reminded():
    return (
        db.select(TicketHistory.id)
        .where(
            TicketHistory.ticket_id == Ticket.id,
            TicketHistory.tipo_evento == TicketEvent.REGLA_APLICADA.value,
            TicketHistory.fecha_hora >= entered_state(),
        )
        .correlate(Ticket)
    )


def waiting(rule: ReglaTicket):
    """Los tickets que están en el estado de la regla y cumplen sus condiciones."""
    return db.select(Ticket.id, entered_state()).where(
        Ticket.activo, Ticket.estado_id == rule.estado_id, *conditions(rule)
    )


def due_at(clock, entered: datetime, hours: int) -> datetime:
    return clock.add_business_seconds(entered, hours * 3600)


def due_reminders(now: datetime) -> list[tuple[int, int]]:
    """Las parejas (regla, ticket) que toca avisar. Cada una se vuelve a comprobar bloqueada."""
    rules = db.session.scalars(
        db.select(ReglaTicket)
        .where(
            ReglaTicket.encendida,
            ReglaTicket.disparador == RuleTrigger.TIEMPO_EN_ESTADO.value,
        )
        .order_by(ReglaTicket.orden, ReglaTicket.id)
    ).all()

    if not rules:
        return []

    clock = resolve_work_calendar().clock
    found = []

    for rule in rules:
        query = waiting(rule).where(
            # En horas corridas no puede haber pasado menos que en horas laborales.
            entered_state() <= now - timedelta(hours=rule.horas),
            ~_reminded()
            .where(TicketHistory.contexto["regla_id"].as_integer() == rule.id)
            .exists(),
        )

        for ticket_id, entered in db.session.execute(query.order_by(Ticket.id)):
            if _is_due(clock, rule, entered, now):
                found.append((rule.id, ticket_id))

    return found


def _is_due(clock, rule: ReglaTicket, entered: datetime, now: datetime) -> bool:
    moment = due_at(clock, entered, rule.horas)

    return rule.encendida_desde <= moment <= now


def send_reminder(rule_id: int, ticket_id: int, now: datetime) -> bool:
    """Avisa si todavía corresponde. No hace commit."""
    ticket = db.session.get(Ticket, ticket_id)
    lock_ticket(ticket)
    rule = db.session.get(ReglaTicket, rule_id, populate_existing=True)

    if not rule.encendida:
        return False

    row = db.session.execute(
        waiting(rule).where(
            Ticket.id == ticket_id,
            ~_reminded()
            .where(TicketHistory.contexto["regla_id"].as_integer() == rule.id)
            .exists(),
        )
    ).first()

    if row is None or not _is_due(resolve_work_calendar().clock, rule, row[1], now):
        return False

    notify_rule_reminder(ticket, rule)
    record_ticket_event(
        ticket,
        TicketEvent.REGLA_APLICADA,
        actor=None,
        detail=f"La regla «{rule.nombre}» envió un recordatorio.",
        context={"regla_id": rule.id, "regla": rule.nombre, "horas": rule.horas},
    )

    return True
