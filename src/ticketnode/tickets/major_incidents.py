"""Incidentes masivos (docs/06, RN-299).

Un incidente que afecta a muchos muestra un aviso a todas las personas. Los tickets afectados son
los relacionados con él (RN-162) y se pueden resolver juntos. Nada hace commit.
"""

from dataclasses import dataclass, field

from sqlalchemy.orm import joinedload

from ..cleaning import single_line
from ..database import closing_time
from ..extensions import db
from ..models import (
    IncidenteMasivo,
    StateAction,
    Ticket,
    TicketEvent,
    TicketKind,
    User,
)
from ..models.incidente_masivo import MAX_NOTICE_LENGTH
from ..notifications.events import notify_major_incident
from ..security import RESOLVED_STATE
from .service import CLOSED_STATE_CODE, TicketRuleError, record_ticket_event
from .versioning import begin_ticket_operation

_FINISHED = frozenset({RESOLVED_STATE, CLOSED_STATE_CODE})


@dataclass
class BatchResult:
    resolved: list[str] = field(default_factory=list)
    # (número, motivo) de los que no se pudieron resolver.
    skipped: list[tuple[str, str]] = field(default_factory=list)


def active_incidents() -> list[IncidenteMasivo]:
    return list(
        db.session.scalars(
            db.select(IncidenteMasivo)
            .where(IncidenteMasivo.fecha_fin.is_(None))
            .options(joinedload(IncidenteMasivo.ticket))
            .order_by(IncidenteMasivo.fecha_inicio, IncidenteMasivo.id)
        )
    )


def active_for(ticket: Ticket) -> IncidenteMasivo | None:
    return db.session.scalar(
        db.select(IncidenteMasivo).where(
            IncidenteMasivo.ticket_id == ticket.id, IncidenteMasivo.fecha_fin.is_(None)
        )
    )


def link_to_incident(ticket: Ticket, incident_id: int | None, actor: User) -> None:
    """Relaciona un ticket recién creado con el incidente que eligió quien lo crea. Si el aviso
    se retiró mientras escribía, no hace nada."""
    from .relations import add_relation

    incident = None if incident_id is None else db.session.get(IncidenteMasivo, incident_id)

    if incident is None or incident.fecha_fin is not None:
        return

    add_relation(
        ticket,
        incident.ticket.public_id,
        actor=actor,
        comment="Indicó que es parte del incidente en curso.",
    )


def declare(ticket: Ticket, notice: str, *, actor: User) -> bool:
    """Declara el incidente como masivo o cambia el texto de su aviso. Devuelve False si no
    cambia nada."""
    # Bloquea el ticket: no se puede declarar mientras otra persona lo resuelve.
    begin_ticket_operation(ticket, actor)
    notice = single_line(notice or "")

    if not notice:
        raise TicketRuleError("Escribe el aviso que verán todas las personas.")

    if len(notice) > MAX_NOTICE_LENGTH:
        raise TicketRuleError(f"El aviso admite hasta {MAX_NOTICE_LENGTH} caracteres.")

    if ticket.tipo != TicketKind.INCIDENTE:
        raise TicketRuleError("Solo un incidente puede declararse como masivo.")

    if ticket.estado.codigo in _FINISHED:
        raise TicketRuleError("Un incidente ya resuelto no puede declararse como masivo.")

    current = active_for(ticket)

    if current is not None and current.aviso == notice:
        return False

    if current is None:
        db.session.add(
            IncidenteMasivo(ticket_id=ticket.id, aviso=notice, creado_por_usuario_id=actor.id)
        )
        db.session.flush()
        notify_major_incident(ticket, actor, notice)

    else:
        current.aviso = notice

    record_ticket_event(
        ticket,
        TicketEvent.INCIDENTE_MASIVO_DECLARADO,
        actor=actor,
        detail="Incidente masivo declarado." if current is None else "Aviso actualizado.",
        context={"aviso": notice},
    )

    return True


def retire(ticket: Ticket, *, actor) -> bool:
    """Retira el aviso, si lo hay. `actor` puede ser el sistema."""
    current = active_for(ticket)

    if current is None:
        return False

    current.fecha_fin = closing_time(current.fecha_inicio)
    current.finalizado_por_usuario_id = getattr(actor, "id", None)
    record_ticket_event(
        ticket,
        TicketEvent.INCIDENTE_MASIVO_RETIRADO,
        actor=actor if getattr(actor, "id", None) else None,
        detail="Aviso de incidente masivo retirado.",
    )

    return True


def pending_tickets(ticket: Ticket) -> list[Ticket]:
    """El incidente y sus relacionados que siguen sin resolver."""
    # Import local: las relaciones usan los cambios de estado, que retiran el aviso.
    from .relations import KIND_RELATED, list_relations

    related = [view.other for view in list_relations(ticket) if view.kind == KIND_RELATED]

    return [item for item in [ticket, *related] if item.estado.codigo not in _FINISHED]


def resolve_together(
    ticket: Ticket, versions: dict[int, int], solution: str, *, actor: User
) -> BatchResult:
    """Resuelve los elegidos (id → versión que se vio) con la misma explicación. El incidente va
    al final, porque al resolverlo se retira el aviso. Cada uno pasa por las reglas de siempre."""
    from .lifecycle import change_state

    chosen = [item for item in pending_tickets(ticket) if item.id in versions]

    if not chosen:
        raise TicketRuleError("Marca al menos un ticket.")

    result = BatchResult()

    for item in sorted(chosen, key=lambda item: (item.id == ticket.id, item.id)):
        try:
            with db.session.begin_nested():
                change_state(
                    item,
                    actor=actor,
                    action=StateAction.RESOLVER,
                    expected_version=versions[item.id],
                    text=solution,
                )
        except TicketRuleError as error:
            result.skipped.append((item.public_id, str(error)))
        else:
            result.resolved.append(item.public_id)

    return result
