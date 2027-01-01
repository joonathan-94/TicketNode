"""El reparto automático de un grupo (docs/06, RN-295): un ticket que entra sin técnico va a quien
menos tickets activos tiene. No hace commit."""

from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import func, select

from ..absences.queries import periods_between
from ..extensions import db
from ..formatting import local_day
from ..groups.shifts import on_duty
from ..models import (
    Estado,
    Grupo,
    Ticket,
    TicketEvent,
    TicketTechnician,
    User,
    UsuarioGrupo,
)
from ..models.transicion_estado import StateAction
from ..notifications.events import notify_assignment, notify_unbalanced_ticket
from ..security import RoleCode, has_any_role
from ..sla.periods import current_time
from ..system_actor import SystemActor
from ..tickets.assignment import add_assignment
from ..tickets.lifecycle import apply_derived_transition
from ..tickets.queries import active_state_condition
from ..tickets.service import full_name, person_snapshot, record_ticket_event

# Sin `id`: la asignación queda sin autor, que es como se anota lo que hizo el Sistema.
_SYSTEM = SystemActor(id=None, name="El reparto automático")


@dataclass(frozen=True)
class Candidate:
    technician: User
    active: int
    last_assigned: datetime | None
    away: bool


def candidates(group_id: int, today: date) -> list[Candidate]:
    """Los técnicos vigentes del grupo, en el orden en que les tocaría; los ausentes, al final."""
    members = [
        user
        for user in db.session.scalars(
            select(User)
            .join(UsuarioGrupo, UsuarioGrupo.usuario_id == User.id)
            .where(
                UsuarioGrupo.grupo_id == group_id,
                UsuarioGrupo.fecha_fin.is_(None),
                User.activo.is_(True),
            )
        )
        if has_any_role(user, RoleCode.TECNICO)
    ]
    ids = [user.id for user in members]

    if not ids:
        return []

    # La misma definición de «activo» que la carga de trabajo.
    active = dict(
        db.session.execute(
            select(TicketTechnician.tecnico_id, func.count(Ticket.id))
            .join(Ticket, Ticket.id == TicketTechnician.ticket_id)
            .join(Estado, Estado.id == Ticket.estado_id)
            .where(
                TicketTechnician.fecha_desasignacion.is_(None),
                TicketTechnician.tecnico_id.in_(ids),
                active_state_condition(),
            )
            .group_by(TicketTechnician.tecnico_id)
        ).all()
    )
    last = dict(
        db.session.execute(
            select(TicketTechnician.tecnico_id, func.max(TicketTechnician.fecha_asignacion))
            .where(TicketTechnician.tecnico_id.in_(ids))
            .group_by(TicketTechnician.tecnico_id)
        ).all()
    )
    # Media jornada fuera también cuenta como ausente.
    away = periods_between(ids, today, today)
    found = [
        Candidate(user, active.get(user.id, 0), last.get(user.id), user.id in away)
        for user in members
    ]

    # Menos tickets; a igualdad, quien lleva más tiempo sin recibir uno.
    return sorted(
        found,
        key=lambda c: (
            c.away,
            c.active,
            c.last_assigned is not None,
            c.last_assigned.timestamp() if c.last_assigned else 0,
            c.technician.id,
        ),
    )


def balance_ticket(ticket: Ticket) -> None:
    """Asigna el ticket si su grupo reparte y todavía no tiene técnico."""
    if ticket.grupo_id is None:
        return

    # Con el grupo bloqueado, dos tickets a la vez no van a la misma persona. Es «sin cambiar su
    # clave»: el bloqueo completo chocaría con el que toma la clave foránea del otro ticket.
    group = db.session.scalar(
        select(Grupo)
        .where(Grupo.id == ticket.grupo_id)
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    )

    if not (group.activo and group.reparto_automatico):
        return

    assigned = db.session.scalar(
        select(TicketTechnician.id)
        .where(
            TicketTechnician.ticket_id == ticket.id,
            TicketTechnician.fecha_desasignacion.is_(None),
        )
        .limit(1)
    )

    if assigned:
        return

    now = current_time()
    # None: los turnos no influyen en este grupo.
    duty = on_duty(group.id, now)
    available = [
        c
        for c in candidates(group.id, local_day(now))
        if not c.away and (duty is None or c.technician.id in duty)
    ]

    if not available:
        notify_unbalanced_ticket(ticket)
        return

    technician = available[0].technician
    assignment = add_assignment(ticket, technician, _SYSTEM)
    record_ticket_event(
        ticket,
        TicketEvent.TECNICO_ASIGNADO,
        actor=None,
        detail=(
            f"Técnico asignado: {full_name(technician)}. "
            f"Reparto automático del grupo «{group.nombre}»."
        ),
        new_value=person_snapshot(technician),
        context={"asignacion_id": assignment.id, "reparto": True},
    )
    apply_derived_transition(
        ticket, actor=None, action=StateAction.ASIGNAR, from_state_code="NUEVO"
    )
    notify_assignment(ticket, _SYSTEM, technician)
