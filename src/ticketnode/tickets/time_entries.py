"""El tiempo dedicado a un ticket, solo del personal (docs/06, RN-292). Es aditivo: no toca el
ticket, su versión, su historial ni el SLA. Nada hace commit."""

from datetime import UTC, date, datetime, timedelta

from sqlalchemy import func
from sqlalchemy.orm import aliased, joinedload

from .. import settings
from ..cleaning import parse_int
from ..configuration import value_of
from ..extensions import db
from ..formatting import local_day
from ..models import RegistroTiempo, Ticket, User
from ..models.registro_tiempo import MAX_ENTRY_MINUTES, MAX_TIME_NOTE_LENGTH
from ..security import STAFF_ROLES, RoleCode, has_any_role
from .service import TicketRuleError
from .versioning import begin_ticket_operation


def can_log_time(user) -> bool:
    return has_any_role(user, *STAFF_ROLES)


def can_correct_time(user, entry: RegistroTiempo, *, now: datetime | None = None) -> bool:
    """El Supervisor y el Administrador, cualquiera; los demás, lo suyo dentro del mismo plazo
    que los comentarios, contado desde que se anotó por primera vez."""
    if has_any_role(user, RoleCode.SUPERVISOR, RoleCode.ADMINISTRADOR):
        return True

    if not can_log_time(user) or entry.usuario_id != user.id:
        return False

    while entry.reemplaza is not None:
        entry = entry.reemplaza

    window = timedelta(minutes=value_of(settings.COMMENT_EDIT_WINDOW_MINUTES))

    return (now or datetime.now(UTC)) <= entry.fecha_registro + window


def is_current():
    """Condición: registros que nadie reemplazó y que no son una anulación."""
    later = aliased(RegistroTiempo)

    return db.and_(
        RegistroTiempo.minutos > 0,
        ~db.exists().where(later.reemplaza_id == RegistroTiempo.id),
    )


def list_entries(ticket: Ticket) -> list[RegistroTiempo]:
    return list(
        db.session.scalars(
            db.select(RegistroTiempo)
            .where(RegistroTiempo.ticket_id == ticket.id, is_current())
            .options(joinedload(RegistroTiempo.usuario))
            .order_by(RegistroTiempo.fecha.desc(), RegistroTiempo.id.desc())
        )
    )


def total_minutes(ticket: Ticket) -> int:
    return db.session.scalar(
        db.select(func.coalesce(func.sum(RegistroTiempo.minutos), 0)).where(
            RegistroTiempo.ticket_id == ticket.id, is_current()
        )
    )


def minutes_by_ticket(ticket_ids: list[int]) -> dict[int, int]:
    return dict(
        db.session.execute(
            db.select(RegistroTiempo.ticket_id, func.sum(RegistroTiempo.minutos))
            .where(RegistroTiempo.ticket_id.in_(ticket_ids), is_current())
            .group_by(RegistroTiempo.ticket_id)
        ).all()
    )


def log_time(
    ticket: Ticket,
    *,
    actor: User,
    minutes,
    day,
    note: str = "",
    replaces_id: int | None = None,
) -> RegistroTiempo:
    """Anota tiempo propio, o corrige el registro `replaces_id`."""
    previous = _begin(ticket, actor, replaces_id)
    number = parse_int(minutes, maximum=MAX_ENTRY_MINUTES)

    if number is None or number < 1:
        raise TicketRuleError(f"Indica los minutos, entre 1 y {MAX_ENTRY_MINUTES}.")

    note = " ".join((note or "").split())

    if len(note) > MAX_TIME_NOTE_LENGTH:
        raise TicketRuleError(f"La nota admite hasta {MAX_TIME_NOTE_LENGTH} caracteres.")

    return _add(ticket, actor, previous, number, _clean_day(ticket, day), note or None)


def void_time(ticket: Ticket, entry_id: int, *, actor: User) -> None:
    previous = _begin(ticket, actor, entry_id)
    _add(ticket, actor, previous, 0, previous.fecha, previous.nota)


def _begin(ticket, actor, entry_id) -> RegistroTiempo | None:
    if not can_log_time(actor):
        raise PermissionError("Solo el personal registra tiempo.")

    # Bloquea el ticket: dos correcciones del mismo registro van una detrás de otra.
    begin_ticket_operation(ticket, actor)

    if entry_id is None:
        return None

    entry = db.session.scalar(
        db.select(RegistroTiempo).where(
            RegistroTiempo.id == entry_id, RegistroTiempo.ticket_id == ticket.id, is_current()
        )
    )

    if entry is None:
        raise TicketRuleError("Ese registro ya no está: alguien lo corrigió o lo anuló.")

    if not can_correct_time(actor, entry):
        raise TicketRuleError("Ya no puedes corregir ese registro.")

    return entry


def _clean_day(ticket, raw) -> date:
    try:
        day = date.fromisoformat((raw or "").strip())
    except ValueError:
        raise TicketRuleError("Indica el día en que se hizo.") from None

    if not local_day(ticket.fecha_creacion) <= day <= local_day(datetime.now(UTC)):
        raise TicketRuleError("El día va entre la creación del ticket y hoy.")

    return day


def _add(ticket, actor, previous, minutes, day, note) -> RegistroTiempo:
    entry = RegistroTiempo(
        ticket_id=ticket.id,
        usuario_id=actor.id if previous is None else previous.usuario_id,
        registrado_por_usuario_id=actor.id,
        minutos=minutes,
        fecha=day,
        nota=note,
        reemplaza_id=None if previous is None else previous.id,
    )
    db.session.add(entry)
    db.session.flush()

    return entry
