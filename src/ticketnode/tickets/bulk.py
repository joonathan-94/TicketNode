"""Acciones masivas sobre tickets elegidos en el listado (docs/06, RN-291): grupo, técnico y
prioridad. Como la reasignación masiva, cada ticket va en su punto de guardado, se bloquean en
orden de id y el que no se puede cambiar se omite con su motivo. No hace commit."""

from collections.abc import Sequence
from dataclasses import dataclass, field

from ..audit import AuditAction, record_admin_event
from ..cleaning import clean_required_reason
from ..extensions import db
from ..models import Grupo, Prioridad, Ticket, User
from ..notifications.events import notify_bulk_assignment
from ..security import can_manage_assignments
from .assignment import assign_technician, list_escalation_technicians, set_group
from .editing import change_priority
from .locking import current_edit_lock
from .service import TicketRuleError, full_name
from .versioning import TicketClosedError, begin_ticket_operation

MAX_BULK_TICKETS = 100


@dataclass(frozen=True)
class SkippedTicket:
    number: str
    reason: str


@dataclass
class BulkResult:
    changed: list[Ticket] = field(default_factory=list)
    skipped: list[SkippedTicket] = field(default_factory=list)


def change_tickets(
    actor: User,
    ticket_ids: Sequence[int],
    *,
    group_id: int | None = None,
    technician_id: int | None = None,
    priority_id: int | None = None,
    reason: str = "",
) -> BulkResult:
    """Aplica lo que venga (None: sin cambios) a cada ticket. `TicketRuleError` detiene todo sin
    dejar nada hecho: no hay nada que cambiar, falta el motivo o un valor no está disponible."""
    if not can_manage_assignments(actor):
        raise PermissionError("Solo el Supervisor y el Administrador pueden cambiar varios.")

    ids = _selection(ticket_ids)
    group, technician, priority, reason = _chosen(group_id, technician_id, priority_id, reason)
    result = BulkResult()
    assigned: list[Ticket] = []

    for ticket_id in ids:
        ticket = db.session.get(Ticket, ticket_id)

        if ticket is None or not ticket.activo:
            continue

        try:
            with db.session.begin_nested():
                changed, newly_assigned = _change(
                    ticket, actor, group_id, technician, priority_id, reason
                )
        except TicketClosedError:
            result.skipped.append(SkippedTicket(ticket.public_id, "El ticket está cerrado."))
        except TicketRuleError as error:
            result.skipped.append(SkippedTicket(ticket.public_id, str(error)))
        else:
            if not changed:
                result.skipped.append(SkippedTicket(ticket.public_id, "Ya estaba así."))
                continue

            result.changed.append(ticket)

            if newly_assigned:
                assigned.append(ticket)

    if assigned:
        notify_bulk_assignment(actor, technician, assigned)

    if result.changed:
        _audit(actor, result, group, technician, priority, reason)

    return result


def _selection(ticket_ids) -> list[int]:
    ids = sorted(set(ticket_ids))

    if not ids:
        raise TicketRuleError("Elige al menos un ticket.")

    if len(ids) > MAX_BULK_TICKETS:
        raise TicketRuleError(f"Se admiten hasta {MAX_BULK_TICKETS} tickets a la vez.")

    return ids


def _chosen(group_id, technician_id, priority_id, reason):
    """Lo elegido, comprobado antes de tocar ningún ticket, y el motivo limpio."""
    if group_id is None and technician_id is None and priority_id is None:
        raise TicketRuleError("Elige qué cambiar: grupo, técnico o prioridad.")

    group = None if group_id is None else db.session.get(Grupo, group_id)

    if group_id is not None and (group is None or not group.activo):
        raise TicketRuleError("El grupo seleccionado no está disponible.")

    technician = next((u for u in list_escalation_technicians() if u.id == technician_id), None)

    if technician_id is not None and technician is None:
        raise TicketRuleError("Elige un técnico activo de la lista.")

    if priority_id is None:
        return group, technician, None, ""

    priority = db.session.get(Prioridad, priority_id)

    if priority is None or not priority.activo:
        raise TicketRuleError("La prioridad seleccionada no está disponible.")

    reason = clean_required_reason(
        reason, TicketRuleError, "Indica el motivo del cambio de prioridad."
    )

    return group, technician, priority, reason


def _change(ticket, actor, group_id, technician, priority_id, reason) -> tuple[bool, bool]:
    """Si cambió algo, y si se le asignó el técnico."""
    begin_ticket_operation(ticket, actor, expire=("tecnicos", "grupo"))

    # Quien lo está editando lo perdería al guardar.
    if group_id is not None or priority_id is not None:
        lock = current_edit_lock(ticket)

        if lock is not None and lock.usuario_id != actor.id:
            raise TicketRuleError(f"Lo está editando {full_name(lock.usuario)}.")

    changed = assigned = False

    if group_id is not None:
        changed = set_group(ticket, group_id, actor=actor, expected_version=ticket.version)

    if technician is not None and all(
        a.tecnico_id != technician.id for a in ticket.tecnicos_vigentes
    ):
        assign_technician(ticket, technician.id, actor=actor, notify=False)
        changed = assigned = True

    if priority_id is not None:
        changed |= change_priority(
            ticket,
            actor=actor,
            expected_version=ticket.version,
            priority_id=priority_id,
            reason=reason,
        )

    return changed, assigned


def _audit(actor, result, group, technician, priority, reason) -> None:
    values = {
        "grupo": None if group is None else group.nombre,
        "tecnico": None if technician is None else technician.username,
        "prioridad": None if priority is None else priority.nombre,
    }

    record_admin_event(
        AuditAction.TICKETS_CAMBIADOS_EN_LOTE,
        actor=actor,
        entity_type="lote_tickets",
        entity_id=result.changed[0].id,
        detail=f"{len(result.changed)} tickets cambiados ({len(result.skipped)} omitidos).",
        new_value={
            "cambio": {key: value for key, value in values.items() if value},
            "tickets": [ticket.public_id for ticket in result.changed],
            "omitidos": {skipped.number: skipped.reason for skipped in result.skipped},
        },
        reason=reason or None,
    )
