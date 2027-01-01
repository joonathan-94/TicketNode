"""Los tickets que se repiten (docs/06, RN-290): la misma cadencia que las tareas
(`tasks/cadence.py`). Ninguna función hace commit."""

from datetime import date

from sqlalchemy.orm import joinedload

from ..audit import AuditAction, record_admin_event
from ..cleaning import parse_int
from ..extensions import db
from ..formatting import local_day
from ..models import (
    Categoria,
    Frequency,
    Grupo,
    Prioridad,
    Ticket,
    TicketKind,
    TicketRecurrente,
    Ubicacion,
    User,
)
from ..models.tarea_recurrente import MAX_REPEAT_EVERY
from ..models.ticket_recurrente import MAX_RECURRING_TITLE_LENGTH
from ..sla.periods import current_time
from ..tasks.cadence import cadence_text, next_date
from ..tasks.validation import clean_day
from ..tasks.workdays import Workdays
from ..tickets.service import (
    TicketRuleError,
    clean_title_and_description,
    create_ticket,
)

MAX_RECURRING = 100
_CADENCE_FIELDS = ("frecuencia", "cada", "dias_semana", "dia_mes", "fecha_inicio", "fecha_fin")
# Lo que se usa si la categoría o la prioridad elegidas se desactivaron después.
FALLBACK_CATEGORY = "SIN_CLASIFICAR"
FALLBACK_PRIORITY = "MEDIA"


class RecurringError(ValueError):
    """Cada problema con el nombre de su campo."""

    def __init__(self, problems: dict[str, str]):
        super().__init__(" ".join(problems.values()))
        self.problems = problems


def list_recurring() -> list[TicketRecurrente]:
    """Primero las que están en marcha, por la que toca antes."""
    return list(
        db.session.scalars(
            db.select(TicketRecurrente)
            .where(TicketRecurrente.activo.is_(True))
            .options(
                joinedload(TicketRecurrente.categoria),
                joinedload(TicketRecurrente.prioridad),
                joinedload(TicketRecurrente.grupo),
            )
            .order_by(
                TicketRecurrente.en_marcha.desc(),
                TicketRecurrente.proxima_fecha.asc().nulls_last(),
                TicketRecurrente.id,
            )
        )
    )


def creation_day(item: TicketRecurrente, workdays: Workdays) -> date | None:
    return None if item.proxima_fecha is None else workdays.starting(item.proxima_fecha)


def save_recurring(item: TicketRecurrente | None, raw: dict, *, actor: User) -> TicketRecurrente:
    """Crea (`item` None) o cambia. Lo que cambie vale para los próximos tickets."""
    values = _clean(raw, item)

    if item is None:
        count = db.session.scalar(
            db.select(db.func.count(TicketRecurrente.id)).where(TicketRecurrente.activo.is_(True))
        )

        if count >= MAX_RECURRING:
            raise RecurringError({"titulo": f"Se admiten hasta {MAX_RECURRING} programados."})

        item = TicketRecurrente(usuario_creacion_id=actor.id, **values)
        _schedule(item)
        db.session.add(item)
        db.session.flush()
        _audit(AuditAction.TICKET_PROGRAMADO, item, actor, cadence_text(item))

        return item

    changed = [name for name, value in values.items() if getattr(item, name) != value]

    if changed:
        for name in changed:
            setattr(item, name, values[name])

        if set(changed) & set(_CADENCE_FIELDS):
            _schedule(item)

        _touch(item, actor, "Cambiado: " + ", ".join(sorted(changed)))

    return item


def pause_recurring(item: TicketRecurrente, paused: bool, *, actor: User) -> None:
    """Al reanudarlo sigue desde hoy: lo que tocaba mientras tanto no se crea."""
    if item.en_marcha != paused:
        return

    item.en_marcha = not paused

    if item.en_marcha:
        _schedule(item)

    _touch(item, actor, "En pausa" if paused else "En marcha")


def remove_recurring(item: TicketRecurrente, *, actor: User) -> None:
    item.activo = item.en_marcha = False
    _touch(item, actor, "Quitado")


def _touch(item: TicketRecurrente, actor: User, detail: str) -> None:
    item.mark_modified(actor)
    db.session.flush()
    _audit(AuditAction.TICKET_PROGRAMADO_MODIFICADO, item, actor, detail)


def _audit(action: AuditAction, item: TicketRecurrente, actor: User, detail: str) -> None:
    record_admin_event(
        action,
        actor=actor,
        entity_type="ticket_programado",
        entity_id=item.id,
        detail=f"«{item.titulo}». {detail}"[:500],
    )


def _schedule(item: TicketRecurrente) -> None:
    today = local_day(current_time())
    created = item.id is not None and db.session.scalar(
        db.select(
            db.exists().where(Ticket.recurrente_id == item.id, Ticket.fecha_ocurrencia == today)
        )
    )
    item.proxima_fecha = next_date(item, today if created else Workdays().ending(today))


def _clean(raw: dict, item: TicketRecurrente | None) -> dict:
    problems: dict[str, str] = {}
    values: dict = {}

    try:
        values["titulo"], values["descripcion"] = clean_title_and_description(
            raw.get("titulo"), raw.get("descripcion")
        )
    except TicketRuleError as error:
        problems["titulo"] = str(error)

    if len(values.get("titulo", "")) > MAX_RECURRING_TITLE_LENGTH:
        problems["titulo"] = f"Máximo {MAX_RECURRING_TITLE_LENGTH} caracteres."

    for name, model, required in (
        ("categoria_id", Categoria, True),
        ("prioridad_id", Prioridad, True),
        ("ubicacion_id", Ubicacion, False),
        ("grupo_id", Grupo, False),
    ):
        number = parse_int(raw.get(name))
        found = None if number is None else db.session.get(model, number)
        # Lo que ya tenía puede seguir aunque se haya desactivado.
        kept = item is not None and number is not None and getattr(item, name) == number

        if found is not None and (found.activo or kept):
            values[name] = found.id
        elif required or raw.get(name):
            problems[name] = "Elige una opción de la lista."
        else:
            values[name] = None

    values |= _clean_cadence(raw, problems)

    if problems:
        raise RecurringError(problems)

    return values


def _clean_cadence(raw: dict, problems: dict) -> dict:
    frequency = raw.get("frecuencia")
    values = dict.fromkeys(_CADENCE_FIELDS) | {"frecuencia": frequency, "cada": 1}

    if frequency not in set(Frequency):
        problems["frecuencia"] = "Elige cada cuánto se repite."

    if frequency in (Frequency.SEMANAL, Frequency.MENSUAL):
        values["cada"] = parse_int(raw.get("cada"), maximum=MAX_REPEAT_EVERY)

        if values["cada"] is None:
            problems["cada"] = f"Escribe un número entre 1 y {MAX_REPEAT_EVERY}."

    if frequency == Frequency.SEMANAL:
        days = sorted(set(raw.get("dias_semana") or ()))
        values["dias_semana"] = days

        if not days or not set(days) <= set(range(1, 8)):
            problems["dias_semana"] = "Marca al menos un día de la semana."

    if frequency == Frequency.MENSUAL:
        values["dia_mes"] = parse_int(raw.get("dia_mes"), maximum=31)

        if values["dia_mes"] is None:
            problems["dia_mes"] = "Escribe un día entre 1 y 31."

    values["fecha_inicio"] = clean_day("fecha_inicio", raw, problems)
    values["fecha_fin"] = clean_day("fecha_fin", raw, problems)
    start, end = values["fecha_inicio"], values["fecha_fin"]

    if start is None:
        problems.setdefault("fecha_inicio", "Elige desde cuándo.")
    elif end is not None and end < start:
        problems["fecha_fin"] = "No puede ser anterior al inicio."

    return values


# --- Crear el que toca ------------------------------------------------------------------------


def due_tickets(today: date) -> list[int]:
    if not Workdays().works(today):
        return []

    return list(
        db.session.scalars(
            db.select(TicketRecurrente.id)
            .where(TicketRecurrente.en_marcha, TicketRecurrente.proxima_fecha <= today)
            .order_by(TicketRecurrente.id)
        )
    )


def create_due_ticket(item_id: int, today: date) -> Ticket | None:
    """Crea el ticket que toca y deja lista la fecha siguiente. None si ya no corresponde: se
    pausó o lo creó otro planificador. Con el planificador detenido varios días se crea uno solo."""
    item = db.session.scalar(
        db.select(TicketRecurrente)
        .where(TicketRecurrente.id == item_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )

    if not item.en_marcha or item.proxima_fecha is None or item.proxima_fecha > today:
        return None

    category = item.categoria
    priority = item.prioridad
    location = None if item.ubicacion_id is None else db.session.get(Ubicacion, item.ubicacion_id)

    if not category.activo:
        category = db.session.scalar(
            db.select(Categoria).where(Categoria.codigo == FALLBACK_CATEGORY)
        )

    if not priority.activo:
        priority = db.session.scalar(
            db.select(Prioridad).where(Prioridad.codigo == FALLBACK_PRIORITY)
        )

    ticket = create_ticket(
        actor=item.creado_por,
        title=item.titulo,
        description=item.descripcion,
        category_id=category.id,
        priority_id=priority.id,
        # Un trabajo programado es algo planificado, no una falla.
        kind=TicketKind.REQUERIMIENTO,
        location_id=location.id if location is not None and location.activo else None,
        system_detail=f"Creado por el ticket programado «{item.titulo}».",
        group_id=item.grupo_id if item.grupo is not None and item.grupo.activo else None,
    )

    ticket.recurrente_id = item.id
    ticket.fecha_ocurrencia = today
    item.proxima_fecha = next_date(item, today)
    db.session.flush()

    return ticket
