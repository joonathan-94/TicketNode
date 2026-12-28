"""Registrar, corregir y anular ausencias (docs/06, RN-225 a RN-227).

**Concurrencia.** Toda operación bloquea primero a la persona ausente (`_lock_person`): así dos
registros simultáneos no pueden pisarse en el calendario. Después se relee la ausencia y se compara
la `version` que se tenía delante.

El motivo y el detalle no se copian en la auditoría, en los avisos ni en el log: solo se dice que
cambiaron. Nada de aquí hace commit.
"""

from collections.abc import Mapping
from datetime import date, timedelta

from sqlalchemy import func

from ..audit import AuditAction, record_admin_event
from ..cleaning import normalize_newlines, single_line
from ..extensions import db
from ..formatting import local_day
from ..models import AbsenceReason, Ausencia, AwayPeriod, DayPart, User
from ..models.ausencia import MAX_ABSENCE_DETAIL_LENGTH
from ..notifications.events import notify_absence
from ..query_params import parse_date
from ..sla.periods import current_time
from .queries import managed_people_condition

ENTITY = "ausencia"
FIELDS = ("motivo", "fecha_inicio", "fecha_fin", "jornada", "detalle")
# Los que solo ve quien la gestiona.
RESERVED = ("motivo", "detalle")

# Fuera de estos límites, lo más probable es un año mal escrito.
MAX_DAYS = 366
MAX_PAST = timedelta(days=365)
MAX_AHEAD = timedelta(days=730)


class AbsenceRuleError(ValueError):
    """Una regla impide la operación. El mensaje se muestra a la persona."""


class AbsenceDataError(AbsenceRuleError):
    """Algún dato no vale: `problems` dice qué campo y por qué."""

    def __init__(self, problems: dict[str, str]) -> None:
        self.problems = problems

        super().__init__(" ".join(problems.values()))


# --- Los datos --------------------------------------------------------------------------------


def _day(name: str, raw: Mapping, problems: dict[str, str]) -> date | None:
    text = single_line(raw.get(name))
    value = parse_date(text)

    if text and value is None:
        problems[name] = "Escribe una fecha válida."

    return value


def clean_absence_data(raw: Mapping, *, current: Ausencia | None = None) -> dict:
    """Los valores listos para guardar, o `AbsenceDataError` con todos los problemas."""
    problems: dict[str, str] = {}
    reason, part = raw.get("motivo"), raw.get("jornada") or DayPart.COMPLETA.value
    first, last = _day("fecha_inicio", raw, problems), _day("fecha_fin", raw, problems)
    detail = normalize_newlines(raw.get("detalle") or "") or None

    if reason not in set(AbsenceReason):
        problems["motivo"] = "Elige un motivo de la lista."

    if detail is not None and len(detail) > MAX_ABSENCE_DETAIL_LENGTH:
        problems["detalle"] = f"Máximo {MAX_ABSENCE_DETAIL_LENGTH} caracteres."

    if first is None:
        problems.setdefault("fecha_inicio", "Indica el primer día.")
    elif "fecha_fin" not in problems:
        # Sin último día, es una ausencia de un solo día.
        last = last or first
        _check_dates(first, last, current, problems)

    if part not in set(DayPart):
        problems["jornada"] = "Elige una opción de la lista."
    elif part != DayPart.COMPLETA and first and last and first != last:
        problems["jornada"] = "Medio día solo sirve para una ausencia de un día."

    if problems:
        raise AbsenceDataError(problems)

    return {
        "motivo": reason,
        "fecha_inicio": first,
        "fecha_fin": last,
        "jornada": part,
        "detalle": detail,
    }


def _check_dates(first: date, last: date, current: Ausencia | None, problems: dict) -> None:
    today = local_day(current_time())
    # Corregir el detalle de una antigua no obliga a cambiar sus fechas.
    same = current is not None and (current.fecha_inicio, current.fecha_fin) == (first, last)

    if last < first:
        problems["fecha_fin"] = "El último día no puede ser anterior al primero."
    elif same:
        return
    elif first < today - MAX_PAST:
        problems["fecha_inicio"] = "No puede empezar hace más de un año."
    elif last > today + MAX_AHEAD:
        problems["fecha_fin"] = "No puede terminar después de dos años desde hoy."
    elif (last - first).days >= MAX_DAYS:
        problems["fecha_fin"] = "Una ausencia no puede durar más de un año."


# --- Bloquear y comprobar ---------------------------------------------------------------------


def _lock_person(user_id: int) -> User | None:
    """Bloquea a la persona y la relee.

    `key_share` deja que otras transacciones sigan guardando lo que apunta a ella (un comentario,
    una asignación), que nada tiene que ver con sus ausencias.
    """
    return db.session.scalar(
        db.select(User)
        .where(User.id == user_id)
        .with_for_update(key_share=True, of=User)
        .execution_options(populate_existing=True)
    )


def _manages(actor: User, person: User) -> bool:
    """Se pregunta a la base, ya con el bloqueo: los grupos que la sesión leyó antes pueden haber
    cambiado de personas o de Supervisores."""
    return bool(
        db.session.scalar(
            db.select(
                db.exists().where(User.id == person.id, managed_people_condition(actor))
            )
        )
    )


def _reload(absence: Ausencia, actor: User, expected_version: int | None) -> None:
    person = _lock_person(absence.usuario_id)
    db.session.refresh(absence)

    if absence.anulada:
        raise AbsenceRuleError("Esta ausencia ya fue anulada.")

    if not _manages(actor, person):
        raise AbsenceRuleError("Ya no puedes cambiar las ausencias de esta persona.")

    if absence.version != expected_version:
        raise AbsenceRuleError(
            "Otra persona modificó esta ausencia mientras tanto. Revisa cómo quedó y vuelve a "
            "hacer tu cambio."
        )


def _check_free(user_id: int, period: AwayPeriod, *, except_id: int | None = None) -> None:
    """Una persona no tiene dos ausencias a la vez."""
    others = db.session.scalars(
        db.select(Ausencia)
        .where(
            Ausencia.usuario_id == user_id,
            Ausencia.fecha_anulacion.is_(None),
            Ausencia.fecha_inicio <= period.last,
            Ausencia.fecha_fin >= period.first,
            Ausencia.id.is_distinct_from(except_id),
        )
        .order_by(Ausencia.fecha_inicio)
        .execution_options(populate_existing=True)
    )

    for other in others:
        if other.periodo.overlaps(period):
            raise AbsenceDataError(
                {"fecha_inicio": f"Ya tiene una ausencia registrada {other.periodo.text}."}
            )


def _period(values: Mapping) -> AwayPeriod:
    return AwayPeriod(values["fecha_inicio"], values["fecha_fin"], DayPart(values["jornada"]))


# --- Operaciones ------------------------------------------------------------------------------


def create_absence(user_id: int | None, raw: Mapping, *, actor: User) -> Ausencia:
    values = clean_absence_data(raw)
    person = None if user_id is None else _lock_person(user_id)

    if person is None or not _manages(actor, person):
        raise AbsenceDataError({"usuario_id": "Elige una persona de la lista."})

    _check_free(person.id, _period(values))
    absence = Ausencia(usuario=person, **values, usuario_creacion_id=actor.id)
    db.session.add(absence)
    db.session.flush()

    _audit(AuditAction.AUSENCIA_REGISTRADA, absence, actor, new=_dates(absence.periodo))
    notify_absence(
        absence,
        actor,
        title="Ausencia registrada",
        team=_if_current("{name} tiene una ausencia {period}.", absence.fecha_fin),
        own="{actor} registró una ausencia tuya {period}.",
    )

    return absence


def update_absence(
    absence: Ausencia, raw: Mapping, *, actor: User, expected_version: int | None
) -> bool:
    """`False`, sin auditar ni avisar, si nada cambió."""
    _reload(absence, actor, expected_version)
    values = clean_absence_data(raw, current=absence)
    changed = {name: value for name, value in values.items() if getattr(absence, name) != value}

    if not changed:
        return False

    before, after = absence.periodo, _period(values)
    _check_free(absence.usuario_id, after, except_id=absence.id)

    for name, value in changed.items():
        setattr(absence, name, value)

    absence.version += 1
    absence.mark_modified(actor)
    db.session.flush()

    reserved = [name for name in RESERVED if name in changed]
    _audit(
        AuditAction.AUSENCIA_MODIFICADA,
        absence,
        actor,
        old=_dates(before) if before != after else None,
        new=(_dates(after) if before != after else {})
        | ({"campos_reservados": reserved} if reserved else {}),
    )
    notify_absence(
        absence,
        actor,
        title="Ausencia modificada",
        team=(
            _if_current("La ausencia de {name} ahora es {period}.", max(before.last, after.last))
            if before != after
            else None
        ),
        own="{actor} modificó tu ausencia: ahora es {period}.",
    )

    return True


def cancel_absence(absence: Ausencia, *, actor: User, expected_version: int | None) -> None:
    _reload(absence, actor, expected_version)

    absence.fecha_anulacion = func.now()
    absence.usuario_anulacion_id = actor.id
    absence.version += 1
    db.session.flush()

    _audit(AuditAction.AUSENCIA_ANULADA, absence, actor, old=_dates(absence.periodo))
    notify_absence(
        absence,
        actor,
        title="Ausencia anulada",
        team=_if_current("Se anuló la ausencia de {name} {period}.", absence.fecha_fin),
        own="{actor} anuló tu ausencia {period}.",
    )


def _if_current(text: str, last: date) -> str | None:
    """Corregir algo que ya pasó no le cambia nada al equipo."""
    return text if last >= local_day(current_time()) else None


def _dates(period: AwayPeriod) -> dict:
    return {
        "fecha_inicio": period.first.isoformat(),
        "fecha_fin": period.last.isoformat(),
        "jornada": period.part.value,
    }


def _audit(action, absence: Ausencia, actor: User, *, old=None, new=None) -> None:
    record_admin_event(
        action,
        actor=actor,
        entity_type=ENTITY,
        entity_id=absence.id,
        detail=f"{absence.usuario.nombre} {absence.usuario.apellido}",
        old_value=old,
        new_value=new,
    )
