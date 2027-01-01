"""Los turnos de soporte de un grupo (docs/06, RN-296). Ninguna función hace commit.

Tres condiciones para que influyan en el reparto: los turnos encendidos en Configuración, el grupo
con «repartir solo entre quienes están de turno» y algún turno suyo con personas. Si falta una,
`on_duty` devuelve None y todo se comporta como sin turnos."""

from collections.abc import Collection
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from sqlalchemy.orm import joinedload, selectinload

from .. import settings
from ..audit import AuditAction, record_admin_event
from ..cleaning import parse_int
from ..configuration import value_of
from ..extensions import db
from ..models import Grupo, ReemplazoTurno, Turno, TurnoPersona, User
from ..models.turno import MAX_ROTATION_WEEKS, MAX_SHIFT_NAME_LENGTH
from ..sla.work_calendar import resolve_work_calendar
from ..tasks.validation import clean_day

MAX_SHIFTS_PER_GROUP = 20


class ShiftInvalid(ValueError):
    def __init__(self, problems: dict[str, str]):
        super().__init__(" ".join(problems.values()))
        self.problems = problems


def shifts_enabled() -> bool:
    return value_of(settings.SHIFTS_ENABLED)


def list_shifts(group_id: int) -> list[Turno]:
    return list(
        db.session.scalars(
            db.select(Turno)
            .where(Turno.grupo_id == group_id, Turno.activo)
            .options(selectinload(Turno.personas).joinedload(TurnoPersona.usuario))
            .order_by(Turno.hora_inicio, Turno.id)
        )
    )


def _replacements(shifts: list[Turno], first: date, last: date) -> dict:
    """`{(turno, día): {titular: reemplazo}}` de esos días."""
    found: dict = {}
    rows = db.session.scalars(
        db.select(ReemplazoTurno)
        .where(
            ReemplazoTurno.turno_id.in_([shift.id for shift in shifts]),
            ReemplazoTurno.activo,
            ReemplazoTurno.fecha.between(first, last),
        )
        .options(joinedload(ReemplazoTurno.reemplazo))
    )

    for row in rows:
        found.setdefault((row.turno_id, row.fecha), {})[row.titular_id] = row.reemplazo

    return found


def runs_on(shift: Turno, day: date, holidays: Collection[date]) -> bool:
    return day.isoweekday() in shift.dias and (shift.cubre_feriados or day not in holidays)


def scheduled(shift: Turno, day: date) -> list[User]:
    """A quién le toca ese día según el turno, antes de los reemplazos."""
    people = [each.usuario for each in shift.personas]

    if not shift.rota_cada or not people:
        return people

    def monday(value: date) -> date:
        return value - timedelta(days=value.weekday())

    weeks = (monday(day) - monday(shift.fecha_inicio)).days // 7

    return [people[(weeks // shift.rota_cada) % len(people)]]


def working(shift: Turno, day: date, replacements: dict) -> list[User]:
    changed = replacements.get((shift.id, day), {})

    return [changed.get(person.id, person) for person in scheduled(shift, day)]


def on_duty(group_id: int, moment: datetime) -> set[int] | None:
    """Quiénes están de turno en ese momento, o None si los turnos no influyen en este grupo."""
    if not shifts_enabled() or not db.session.get(Grupo, group_id).reparto_por_turnos:
        return None

    shifts = [shift for shift in list_shifts(group_id) if shift.personas]

    if not shifts:
        return None

    clock = resolve_work_calendar().clock
    local = moment.astimezone(clock.zone)
    today = local.date()
    # Uno que cruza la medianoche empezó ayer.
    days = (today - timedelta(days=1), today)
    replacements = _replacements(shifts, days[0], today)
    found: set[int] = set()

    for day in days:
        for shift in shifts:
            if not runs_on(shift, day, clock.holidays):
                continue

            start = clock.at(day, shift.hora_inicio)
            end_day = day if shift.hora_fin > shift.hora_inicio else day + timedelta(days=1)

            if start <= local < clock.at(end_day, shift.hora_fin):
                found.update(person.id for person in working(shift, day, replacements))

    return found


@dataclass(frozen=True)
class Slot:
    day: date
    shift: Turno
    people: list[User]


def upcoming(group_id: int, first: date, days: int = 7) -> list[Slot]:
    """Quién está de turno en los próximos días, con los reemplazos ya aplicados."""
    shifts = list_shifts(group_id)
    holidays = resolve_work_calendar().clock.holidays
    replacements = _replacements(shifts, first, first + timedelta(days=days - 1))

    return [
        Slot(day, shift, working(shift, day, replacements))
        for day in (first + timedelta(days=offset) for offset in range(days))
        for shift in shifts
        if runs_on(shift, day, holidays)
    ]


def save_shift(
    shift: Turno | None, group: Grupo, raw: dict, members: list[User], *, actor: User
) -> Turno:
    """`raw["personas"]` son ids de `members`; `raw["orden"]`, `{id: número}` para la rotación."""
    values, people = _clean(raw, shift, group, members)

    if shift is None:
        shift = Turno(grupo_id=group.id, usuario_creacion_id=actor.id, **values)
        db.session.add(shift)
        detail = "Creado."
    else:
        for name, value in values.items():
            setattr(shift, name, value)

        shift.mark_modified(actor)
        detail = "Modificado."
        # Primero se borran: la clave es turno y persona.
        shift.personas.clear()
        db.session.flush()

    shift.personas.extend(
        TurnoPersona(usuario_id=person, posicion=number)
        for number, person in enumerate(people, start=1)
    )
    db.session.flush()
    action = AuditAction.TURNO_CREADO if detail == "Creado." else AuditAction.TURNO_MODIFICADO
    _audit(action, shift, actor, detail)

    return shift


def remove_shift(shift: Turno, *, actor: User) -> None:
    shift.activo = False
    shift.mark_modified(actor)
    db.session.flush()
    _audit(AuditAction.TURNO_MODIFICADO, shift, actor, "Quitado.")


def add_replacement(
    shift: Turno, raw: dict, members: list[User], *, actor: User, today: date
) -> ReemplazoTurno:
    problems: dict[str, str] = {}
    day = clean_day("fecha", raw, problems)
    holder = parse_int(raw.get("titular_id"))
    cover = parse_int(raw.get("reemplazo_id"))
    holidays = resolve_work_calendar().clock.holidays

    if "fecha" not in problems and (day is None or day < today):
        problems["fecha"] = "Elige una fecha desde hoy."
    elif day is not None and not runs_on(shift, day, holidays):
        problems["fecha"] = "El turno no funciona ese día."
    elif day is not None and holder not in {person.id for person in scheduled(shift, day)}:
        problems["titular_id"] = "Esa persona no está en el turno ese día."

    if cover not in {person.id for person in members} or cover == holder:
        problems["reemplazo_id"] = "Elige a otra persona técnica del grupo."

    if not problems and db.session.scalar(
        db.select(ReemplazoTurno.id).where(
            ReemplazoTurno.turno_id == shift.id,
            ReemplazoTurno.fecha == day,
            ReemplazoTurno.titular_id == holder,
            ReemplazoTurno.activo,
        )
    ):
        problems["titular_id"] = "Esa persona ya tiene reemplazo ese día."

    if problems:
        raise ShiftInvalid(problems)

    replacement = ReemplazoTurno(
        turno_id=shift.id,
        fecha=day,
        titular_id=holder,
        reemplazo_id=cover,
        usuario_creacion_id=actor.id,
    )
    db.session.add(replacement)
    db.session.flush()
    _audit(AuditAction.TURNO_MODIFICADO, shift, actor, f"Reemplazo para el {day:%d-%m-%Y}.")

    return replacement


def remove_replacement(replacement: ReemplazoTurno, shift: Turno, *, actor: User) -> None:
    replacement.activo = False
    db.session.flush()
    _audit(
        AuditAction.TURNO_MODIFICADO,
        shift,
        actor,
        f"Reemplazo del {replacement.fecha:%d-%m-%Y} quitado.",
    )


def _audit(action: AuditAction, shift: Turno, actor: User, detail: str) -> None:
    record_admin_event(
        action,
        actor=actor,
        entity_type="turno",
        entity_id=shift.id,
        detail=f"«{shift.nombre}». {detail}"[:500],
    )


def _hour(name: str, raw: dict, problems: dict):
    try:
        return datetime.strptime((raw.get(name) or "").strip(), "%H:%M").time()
    except ValueError:
        problems[name] = "Escribe una hora, como 18:00."


def _clean(raw: dict, shift, group: Grupo, members: list[User]) -> tuple[dict, list[int]]:
    problems: dict[str, str] = {}
    name = " ".join((raw.get("nombre") or "").split())
    days = sorted(set(raw.get("dias_semana") or ()))

    if not name or len(name) > MAX_SHIFT_NAME_LENGTH:
        problems["nombre"] = f"Escribe un nombre de hasta {MAX_SHIFT_NAME_LENGTH} caracteres."

    if shift is None and len(list_shifts(group.id)) >= MAX_SHIFTS_PER_GROUP:
        problems["nombre"] = f"Un grupo admite hasta {MAX_SHIFTS_PER_GROUP} turnos."

    if not days or not set(days) <= set(range(1, 8)):
        problems["dias_semana"] = "Marca al menos un día de la semana."

    values = {
        "nombre": name,
        "dias": days,
        "hora_inicio": _hour("hora_inicio", raw, problems),
        "hora_fin": _hour("hora_fin", raw, problems),
        "cubre_feriados": bool(raw.get("cubre_feriados")),
        "rota_cada": None,
        "fecha_inicio": None,
    }

    if raw.get("rota_cada"):
        values["rota_cada"] = parse_int(raw.get("rota_cada"), maximum=MAX_ROTATION_WEEKS)
        values["fecha_inicio"] = clean_day("fecha_inicio", raw, problems)

        if not values["rota_cada"]:
            problems["rota_cada"] = f"Escribe un número entre 1 y {MAX_ROTATION_WEEKS}."

        if values["fecha_inicio"] is None:
            problems.setdefault("fecha_inicio", "Elige desde qué semana rota.")

    allowed = {person.id for person in members}
    chosen = [number for number in raw.get("personas") or () if number in allowed]
    order = raw.get("orden") or {}
    # Sin número, al final y en el orden de la lista (por nombre).
    names = [person.id for person in members]
    people = sorted(set(chosen), key=lambda i: (order.get(i) or 999, names.index(i)))

    if not people:
        problems["personas"] = "Elige al menos una persona."

    if problems:
        raise ShiftInvalid(problems)

    return values, people
