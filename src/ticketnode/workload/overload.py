"""El aviso de sobrecarga (docs/06, RN-287): quién acaba de llegar a «carga alta».

La marca `usuarios.fecha_aviso_sobrecarga` dice que ya se avisó; se quita cuando la persona
vuelve a estar por debajo, y entonces puede avisarse de nuevo. Se escribe con SQL de Core:
es del sistema, no una modificación de la cuenta.
"""

from datetime import datetime

from sqlalchemy import func, select, update

from .. import settings
from ..configuration import value_of
from ..extensions import db
from ..models import Estado, Ticket, TicketTechnician, User
from ..tickets.queries import active_state_condition


def _over_threshold() -> dict[int, int]:
    """Los tickets activos de quien está en carga alta, con la misma definición que la carga de
    trabajo."""
    threshold = value_of(settings.WORKLOAD_HIGH_ACTIVE_TICKETS)

    if threshold <= 0:
        return {}

    total = func.count(Ticket.id)

    return dict(
        db.session.execute(
            select(TicketTechnician.tecnico_id, total)
            .join(Ticket, Ticket.id == TicketTechnician.ticket_id)
            .join(Estado, Estado.id == Ticket.estado_id)
            .join(User, User.id == TicketTechnician.tecnico_id)
            .where(
                TicketTechnician.fecha_desasignacion.is_(None),
                active_state_condition(),
                User.activo.is_(True),
            )
            .group_by(TicketTechnician.tecnico_id)
            .having(total >= threshold)
        ).all()
    )


def claim_overloaded(now: datetime) -> list[tuple[User, int]]:
    """Quiénes hay que avisar ahora, con cuántos tickets activos, dejando su marca. No hace
    commit: si el aviso falla, la marca se deshace con él."""
    over = _over_threshold()
    table = User.__table__
    # Primero se quita la marca a quien ya bajó.
    db.session.execute(
        update(table)
        .where(table.c.fecha_aviso_sobrecarga.is_not(None), table.c.id.not_in(over))
        .values(fecha_aviso_sobrecarga=None)
    )

    if not over:
        return []

    # La condición «sin marca» en el propio UPDATE hace que dos planificadores no avisen dos veces.
    claimed = db.session.scalars(
        update(table)
        .where(table.c.id.in_(over), table.c.fecha_aviso_sobrecarga.is_(None))
        .values(fecha_aviso_sobrecarga=now)
        .returning(table.c.id)
    ).all()

    return [(db.session.get(User, user_id), over[user_id]) for user_id in sorted(claimed)]
