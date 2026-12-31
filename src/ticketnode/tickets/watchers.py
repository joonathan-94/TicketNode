"""Seguir un ticket (docs/06, RN-289). Ninguna función hace commit."""

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert

from ..extensions import db
from ..models import Role, Ticket, TicketObservador, User
from ..security import STAFF_ROLES


def set_watching(ticket: Ticket, watching: bool, *, user: User) -> None:
    """Sigue o deja de seguir. No es un cambio del ticket: no sube su versión ni va al
    historial, y vale también con el ticket cerrado."""
    if watching:
        db.session.execute(
            insert(TicketObservador)
            .values(ticket_id=ticket.id, usuario_id=user.id)
            .on_conflict_do_nothing()
        )
    else:
        db.session.execute(
            delete(TicketObservador).where(
                TicketObservador.ticket_id == ticket.id, TicketObservador.usuario_id == user.id
            )
        )


def watchers_of(ticket: Ticket) -> list[User]:
    """Quienes lo siguen y todavía pueden: personal activo."""
    return list(
        db.session.scalars(
            select(User)
            .join(TicketObservador, TicketObservador.usuario_id == User.id)
            .join(Role, Role.id == User.rol_id)
            .where(
                TicketObservador.ticket_id == ticket.id,
                User.activo.is_(True),
                Role.codigo.in_([role.value for role in STAFF_ROLES]),
            )
            .order_by(User.id)
        )
    )
