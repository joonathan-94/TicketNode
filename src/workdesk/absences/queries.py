"""Lecturas de las ausencias. Quién ve qué se decide en la consulta (docs/06, RN-226).

Lo que usan las demás pantallas (la reasignación, los sprints) sale de `away_people` y
`periods_between`, que devuelven solo fechas: el motivo no llega a ellas.
"""

from collections.abc import Collection
from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy import false, func, true
from sqlalchemy.orm import contains_eager

from ..extensions import db
from ..models import (
    Ausencia,
    AwayPeriod,
    DayPart,
    Estado,
    Grupo,
    GrupoSupervisor,
    Role,
    Ticket,
    TicketTechnician,
    User,
    UsuarioGrupo,
)
from ..search import escape_like
from ..security import STAFF_ROLES, RoleCode, can_use_absences, has_any_role
from ..tickets.queries import active_state_condition

PAGE_SIZE = 20
MAX_SEARCH_LENGTH = 100
# Con cuántos días de anticipación se avisa en otras pantallas que alguien se va a ausentar.
NOTICE_DAYS = 14

PAST = "anteriores"
MINE = "yo"
TEAM = "equipo"

_STAFF = [role.value for role in STAFF_ROLES]


# --- Quién ve qué -----------------------------------------------------------------------------


def _staff_condition():
    return db.and_(
        User.activo.is_(True), User.rol_id.in_(db.select(Role.id).where(Role.codigo.in_(_STAFF)))
    )


def _team_condition(user):
    """Las personas de los grupos activos que supervisa."""
    if not has_any_role(user, RoleCode.SUPERVISOR):
        return false()

    return User.id.in_(
        db.select(UsuarioGrupo.usuario_id)
        .join(Grupo, Grupo.id == UsuarioGrupo.grupo_id)
        .join(GrupoSupervisor, GrupoSupervisor.grupo_id == Grupo.id)
        .where(
            UsuarioGrupo.fecha_fin.is_(None),
            Grupo.activo.is_(True),
            GrupoSupervisor.supervisor_id == user.id,
            GrupoSupervisor.fecha_fin.is_(None),
        )
    )


def managed_people_condition(user):
    """Las personas cuyas ausencias gestiona `user`: el equivalente de `can_manage_absences_of`."""
    if not can_use_absences(user):
        return false()

    if has_any_role(user, RoleCode.ADMINISTRADOR):
        return _staff_condition()

    return db.and_(_staff_condition(), db.or_(User.id == user.id, _team_condition(user)))


def visible_absences_condition(user, today: date):
    """El equivalente de `can_view_absence`. Necesita `User` (la persona ausente) en el JOIN."""
    if not can_use_absences(user):
        return false()

    return db.and_(
        Ausencia.fecha_anulacion.is_(None),
        _staff_condition(),
        db.or_(Ausencia.fecha_fin >= today, managed_people_condition(user)),
    )


# --- El listado -------------------------------------------------------------------------------


@dataclass(frozen=True)
class AbsenceFilters:
    """Ya validados: un valor que no corresponde llega vacío."""

    text: str = ""
    # `MINE`, `TEAM` o el id de un grupo.
    who: str = ""
    when: str = ""

    def params(self) -> dict:
        return {"q": self.text or None, "quien": self.who or None, "cuando": self.when or None}


@dataclass(frozen=True)
class AbsenceRow:
    """Una ausencia como la puede ver quien la mira. Si no la gestiona, sin motivo ni detalle."""

    id: int
    person: User
    period: AwayPeriod
    managed: bool
    reason: str | None
    detail: str | None


def list_absences(user: User, filters: AbsenceFilters, today: date, page: int = 1):
    """Una página del listado y sus filas."""
    statement = (
        db.select(Ausencia)
        .join(Ausencia.usuario)
        .where(visible_absences_condition(user, today), _who(user, filters.who))
        .options(contains_eager(Ausencia.usuario))
    )
    text = filters.text.strip()[:MAX_SEARCH_LENGTH]

    if text:
        pattern = f"%{escape_like(text)}%"
        statement = statement.where(
            db.or_(
                User.username.ilike(pattern, escape="\\"),
                (User.nombre + " " + User.apellido).ilike(pattern, escape="\\"),
            )
        )

    if filters.when == PAST:
        statement = statement.where(Ausencia.fecha_fin < today).order_by(
            Ausencia.fecha_fin.desc(), Ausencia.id.desc()
        )
    else:
        statement = statement.where(Ausencia.fecha_fin >= today).order_by(
            Ausencia.fecha_inicio, func.lower(User.apellido), Ausencia.id
        )

    pagination = db.paginate(
        statement, page=page, per_page=PAGE_SIZE, max_per_page=PAGE_SIZE, error_out=False
    )
    managed = _managed_among(user, {absence.usuario_id for absence in pagination.items})

    return pagination, [_row(a, a.usuario_id in managed) for a in pagination.items]


def _who(user: User, who: str):
    if not who:
        return true()

    if who == MINE:
        return User.id == user.id

    if who == TEAM:
        return _team_condition(user)

    return User.id.in_(
        db.select(UsuarioGrupo.usuario_id).where(
            UsuarioGrupo.grupo_id == int(who), UsuarioGrupo.fecha_fin.is_(None)
        )
    )


def _managed_among(user: User, people: Collection[int]) -> set[int]:
    if not people:
        return set()

    return set(
        db.session.scalars(
            db.select(User.id).where(User.id.in_(people), managed_people_condition(user))
        )
    )


def _row(absence: Ausencia, managed: bool) -> AbsenceRow:
    return AbsenceRow(
        absence.id,
        absence.usuario,
        absence.periodo,
        managed,
        absence.motivo_nombre if managed else None,
        absence.detalle if managed else None,
    )


def list_managed_people(user: User) -> list[User]:
    """Las personas a las que `user` les puede registrar una ausencia."""
    return list(
        db.session.scalars(
            db.select(User)
            .where(managed_people_condition(user))
            .order_by(func.lower(User.apellido), func.lower(User.nombre), User.id)
        )
    )


def active_ticket_counts(people: Collection[int]) -> dict[int, int]:
    """Cuántos tickets en trabajo tiene asignados cada persona."""
    if not people:
        return {}

    rows = db.session.execute(
        db.select(TicketTechnician.tecnico_id, func.count())
        .join(Ticket, Ticket.id == TicketTechnician.ticket_id)
        .join(Estado, Estado.id == Ticket.estado_id)
        .where(
            TicketTechnician.tecnico_id.in_(people),
            TicketTechnician.fecha_desasignacion.is_(None),
            active_state_condition(),
        )
        .group_by(TicketTechnician.tecnico_id)
    )

    return {person: total for person, total in rows}


# --- Para las demás pantallas -----------------------------------------------------------------


def periods_between(
    people: Collection[int], first: date, last: date
) -> dict[int, list[AwayPeriod]]:
    """Cuándo falta cada persona entre esos días, en orden."""
    found: dict[int, list[AwayPeriod]] = {}

    if not people:
        return found

    rows = db.session.execute(
        db.select(
            Ausencia.usuario_id, Ausencia.fecha_inicio, Ausencia.fecha_fin, Ausencia.jornada
        )
        .where(
            Ausencia.usuario_id.in_(people),
            Ausencia.fecha_anulacion.is_(None),
            Ausencia.fecha_inicio <= last,
            Ausencia.fecha_fin >= first,
        )
        .order_by(Ausencia.fecha_inicio, Ausencia.jornada, Ausencia.id)
    )

    for person, start, end, part in rows:
        found.setdefault(person, []).append(AwayPeriod(start, end, DayPart(part)))

    return found


def away_people(people: Collection[int], today: date) -> dict[int, AwayPeriod]:
    """La ausencia en curso de cada persona, o la primera que empieza en los próximos
    `NOTICE_DAYS` días."""
    found = periods_between(people, today, today + timedelta(days=NOTICE_DAYS))

    return {person: periods[0] for person, periods in found.items()}
