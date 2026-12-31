"""Las tareas que se repiten (EVO-57; docs/06, RN-255 a RN-257).

Las programa quien participa en el proyecto y las crea el planificador, una sola vez por fecha y
aunque la anterior siga sin terminar. Quién puede hacer cada cosa lo comprueban las rutas. Nada hace
commit.
"""

from collections.abc import Iterable
from datetime import date

from sqlalchemy import case, delete, func
from sqlalchemy.orm import joinedload, selectinload

from ..cleaning import parse_int
from ..extensions import db
from ..formatting import local_day
from ..models import (
    EstadoTareaProyecto,
    Frequency,
    ProjectEvent,
    Proyecto,
    Tarea,
    TareaRecurrente,
    TareaRecurrenteEtiqueta,
    TareaRecurrenteResponsable,
    User,
)
from ..models.tarea import FINISHED_CATEGORIES
from ..models.tarea_recurrente import MAX_REPEAT_EVERY, MAX_REPEAT_WORKDAYS
from ..projects.base import (
    ProjectDataError,
    ProjectRuleError,
    full_name,
    lock_editable,
    lock_project,
)
from ..projects.history import record_event
from ..projects.queries import editable_project_condition
from ..projects.rules import participant_ids
from ..sla.periods import current_time
from ..system_actor import SystemActor
from . import service
from .cadence import cadence_text, next_date
from .custom import clean_labels
from .validation import clean_day, clean_task_data
from .workdays import Workdays

E = ProjectEvent

MAX_RECURRING = 50

FIELDS = (
    "titulo",
    "descripcion",
    "tipo_id",
    "prioridad_id",
    "plazo",
    "frecuencia",
    "cada",
    "dias_semana",
    "dia_mes",
    "fecha_inicio",
    "fecha_fin",
)
_TASK_FIELDS = ("titulo", "descripcion", "tipo_id", "prioridad_id")
_CADENCE_FIELDS = ("frecuencia", "cada", "dias_semana", "dia_mes", "fecha_inicio", "fecha_fin")


# --- Leer ------------------------------------------------------------------------------------


def list_recurring(project: Proyecto) -> list[TareaRecurrente]:
    """Primero las que están en marcha, por la que toca antes."""
    return list(
        db.session.scalars(
            db.select(TareaRecurrente)
            .where(TareaRecurrente.proyecto_id == project.id, TareaRecurrente.activo.is_(True))
            .options(
                joinedload(TareaRecurrente.creado_por), selectinload(TareaRecurrente.responsables)
            )
            .order_by(
                TareaRecurrente.en_marcha.desc(),
                TareaRecurrente.proxima_fecha.asc().nulls_last(),
                TareaRecurrente.id,
            )
        )
    )


def get_recurring(project: Proyecto, item_id: int) -> TareaRecurrente | None:
    return db.session.scalar(
        db.select(TareaRecurrente).where(
            TareaRecurrente.id == item_id,
            TareaRecurrente.proyecto_id == project.id,
            TareaRecurrente.activo.is_(True),
        )
    )


def created_so_far(project: Proyecto) -> dict[int, tuple[int, int]]:
    """Cuántas tareas creó cada una y cuántas siguen sin terminar, por id."""
    pending = EstadoTareaProyecto.categoria.not_in([c.value for c in FINISHED_CATEGORIES])
    rows = db.session.execute(
        db.select(Tarea.recurrente_id, func.count(), func.count(case((pending, 1))))
        .join(EstadoTareaProyecto, EstadoTareaProyecto.id == Tarea.estado_id)
        .where(Tarea.proyecto_id == project.id, Tarea.recurrente_id.is_not(None))
        .group_by(Tarea.recurrente_id)
    )

    return {item_id: (count, open_count) for item_id, count, open_count in rows}


def creation_day(item: TareaRecurrente, workdays: Workdays) -> date | None:
    """El día en que se creará la próxima: la fecha que toca o, si no es laboral, el siguiente que lo
    sea."""
    return None if item.proxima_fecha is None else workdays.starting(item.proxima_fecha)


# --- Escribir --------------------------------------------------------------------------------


def add_recurring(
    project: Proyecto,
    raw: dict,
    *,
    actor: User,
    assignee_ids: Iterable[int] = (),
    label_ids: Iterable[int] = (),
) -> TareaRecurrente:
    lock_editable(project)

    count = db.session.scalar(
        db.select(func.count(TareaRecurrente.id)).where(
            TareaRecurrente.proyecto_id == project.id, TareaRecurrente.activo.is_(True)
        )
    )

    if count >= MAX_RECURRING:
        raise ProjectRuleError(f"Un proyecto admite hasta {MAX_RECURRING} tareas que se repiten.")

    values, people, labels = _clean(project, raw, assignee_ids, label_ids)
    item = TareaRecurrente(proyecto_id=project.id, usuario_creacion_id=actor.id, **values)
    _schedule(item)
    db.session.add(item)
    db.session.flush()
    _set_people(item, people)
    _set_labels(item, labels)
    _record(E.RECURRENTE_PROGRAMADA, item, actor, new={"cadencia": cadence_text(item)})

    return item


def update_recurring(
    item: TareaRecurrente,
    raw: dict,
    *,
    actor: User,
    assignee_ids: Iterable[int],
    label_ids: Iterable[int],
    expected_version: int | None,
) -> bool:
    """Cambia la próxima y las siguientes: las que ya creó no se tocan. `False` si nada cambió."""
    _open(item)

    if item.version != expected_version:
        raise ProjectRuleError(
            "Otra persona cambió esta tarea que se repite mientras la editabas. No se guardó nada: "
            "revisa cómo quedó y vuelve a intentarlo."
        )

    values, people, labels = _clean(item.proyecto, raw, assignee_ids, label_ids, item)
    changed = {field: v for field, v in values.items() if getattr(item, field) != v}
    before = _described(item)

    for field, value in changed.items():
        setattr(item, field, value)

    if changed.keys() & set(_CADENCE_FIELDS):
        _schedule(item)

    moved = [_set_people(item, people), _set_labels(item, labels)]

    if not changed and not any(moved):
        return False

    _touch(item, actor)
    after = _described(item)
    _record(
        E.RECURRENTE_MODIFICADA,
        item,
        actor,
        old={key: value for key, value in before.items() if value != after[key]},
        new={key: value for key, value in after.items() if value != before[key]},
    )

    return True


def pause_recurring(item: TareaRecurrente, paused: bool, *, actor: User) -> bool:
    """La pausa o la reanuda. Al reanudarla sigue desde hoy: lo que tocaba mientras tanto no se
    crea. `False` si ya estaba así."""
    _open(item)

    if item.en_marcha != paused:
        return False

    item.en_marcha = not paused

    if item.en_marcha:
        _schedule(item)

    _touch(item, actor)
    _record(
        E.RECURRENTE_MODIFICADA,
        item,
        actor,
        new={"situacion": "En pausa" if paused else "En marcha"},
    )

    return True


def remove_recurring(item: TareaRecurrente, *, actor: User) -> None:
    """Deja de crear tareas. Las que creó se conservan."""
    _open(item)
    item.activo = item.en_marcha = False
    _touch(item, actor)
    _record(E.RECURRENTE_QUITADA, item, actor)


def _open(item: TareaRecurrente) -> None:
    lock_editable(item.proyecto, item)

    if not item.activo:
        raise ProjectRuleError("Esta tarea que se repite ya no existe.")


def _schedule(item: TareaRecurrente) -> None:
    """Calcula cuál es la próxima. Lo que cayó en días no laborales todavía cuenta: se crea en el
    primero que lo es."""
    workdays = Workdays()
    today = local_day(current_time())
    created = item.id is not None and db.session.scalar(
        db.select(
            db.exists().where(Tarea.recurrente_id == item.id, Tarea.fecha_ocurrencia == today)
        )
    )
    after = today if created else workdays.ending(today)
    item.proxima_fecha = next_date(item, after)


def _set_people(item: TareaRecurrente, wanted: set[int]) -> bool:
    return _set_links(item, TareaRecurrenteResponsable.usuario_id, "responsables", wanted)


def _set_labels(item: TareaRecurrente, wanted: set[int]) -> bool:
    return _set_links(item, TareaRecurrenteEtiqueta.etiqueta_id, "etiquetas", wanted)


def _set_links(item: TareaRecurrente, column, name: str, wanted: set[int]) -> bool:
    """Deja `wanted` en la tabla de `column`. Una etiqueta archivada que ya tenía se conserva."""
    current = {each.id for each in getattr(item, name)}

    if wanted == current:
        return False

    model = column.class_
    db.session.execute(
        delete(model).where(model.recurrente_id == item.id, column.in_(current - wanted))
    )
    extra = {"proyecto_id": item.proyecto_id} if name == "etiquetas" else {}
    db.session.add_all(
        model(recurrente_id=item.id, **{column.key: each}, **extra)
        for each in sorted(wanted - current)
    )
    db.session.flush()
    db.session.expire(item, [name])

    return True


def _touch(item: TareaRecurrente, actor: User) -> None:
    item.version += 1
    item.mark_modified(actor)
    db.session.flush()


def _described(item: TareaRecurrente) -> dict:
    return {
        "titulo": item.titulo,
        "descripcion": item.descripcion,
        "cadencia": cadence_text(item),
        "plazo": days_text(item.plazo),
        "fecha_inicio": item.fecha_inicio.isoformat(),
        "fecha_fin": None if item.fecha_fin is None else item.fecha_fin.isoformat(),
        "tipo_id": None if item.tipo_id is None else _catalog_name(item, "tipo"),
        "prioridad_id": None if item.prioridad_id is None else _catalog_name(item, "prioridad"),
        "responsable": [full_name(user) for user in item.responsables],
        "etiquetas": [label.nombre for label in item.etiquetas],
    }


def _catalog_name(item: TareaRecurrente, name: str) -> str:
    # Su clave acaba de cambiar y todavía no se guardó.
    db.session.flush()
    db.session.expire(item, [name])

    return getattr(item, name).nombre


def days_text(days: int) -> str:
    """El plazo con palabras."""
    if days == 0:
        return "El mismo día"

    return "Un día laboral más" if days == 1 else f"{days} días laborales más"


def _record(event: ProjectEvent, item: TareaRecurrente, actor: User, *, old=None, new=None):
    record_event(
        event,
        project=item.proyecto,
        actor=actor,
        old={"recurrente": item.titulo, **old} if old is not None else None,
        new={"recurrente": item.titulo, **(new or {})},
    )


# --- Validar ---------------------------------------------------------------------------------


def _clean(
    project: Proyecto,
    raw: dict,
    assignee_ids: Iterable[int],
    label_ids: Iterable[int],
    item: TareaRecurrente | None = None,
) -> tuple[dict, set[int], set[int]]:
    problems: dict[str, str] = {}
    values = _clean_cadence(raw, problems)
    labels: set[int] = set()

    try:
        # Un hito necesita su fecha: la tendrá cuando se cree.
        task = clean_task_data(
            {field: raw.get(field) for field in _TASK_FIELDS} | {"fecha_fin": "2000-01-01"},
            current=item,
        )
        values |= {field: task[field] for field in _TASK_FIELDS}
    except ProjectDataError as error:
        problems |= error.problems

    try:
        labels = clean_labels(project, label_ids)
    except ProjectDataError as error:
        problems |= error.problems

    people = set(assignee_ids)
    known = set() if item is None else {user.id for user in item.responsables}

    if people - known - participant_ids(project):
        problems["responsables"] = "Elige entre las personas que participan en el proyecto."

    if problems:
        raise ProjectDataError(problems)

    return values, people, labels


def _clean_cadence(raw: dict, problems: dict) -> dict:
    frequency = raw.get("frecuencia")
    values = dict.fromkeys(_CADENCE_FIELDS) | {"frecuencia": frequency, "cada": 1}

    if frequency not in set(Frequency):
        problems["frecuencia"] = "Elige cada cuánto se repite."
        frequency = None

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

    values["plazo"] = parse_int(raw.get("plazo") or "0", minimum=0, maximum=MAX_REPEAT_WORKDAYS)

    if values["plazo"] is None:
        problems["plazo"] = f"Escribe un número entre 0 y {MAX_REPEAT_WORKDAYS}."

    values["fecha_inicio"] = clean_day("fecha_inicio", raw, problems)
    values["fecha_fin"] = clean_day("fecha_fin", raw, problems)
    start, end = values["fecha_inicio"], values["fecha_fin"]

    if start is None:
        problems.setdefault("fecha_inicio", "Elige desde cuándo.")
    elif end is not None and end < start:
        problems["fecha_fin"] = "No puede ser anterior al inicio."

    return values


# --- Crear la que toca -----------------------------------------------------------------------


def due_recurring(today: date) -> list[int]:
    """Las que tienen una tarea por crear, si hoy se trabaja."""
    if not Workdays().works(today):
        return []

    return list(
        db.session.scalars(
            db.select(TareaRecurrente.id)
            .join(Proyecto, Proyecto.id == TareaRecurrente.proyecto_id)
            .where(
                TareaRecurrente.en_marcha,
                TareaRecurrente.proxima_fecha <= today,
                editable_project_condition(),
            )
            .order_by(TareaRecurrente.id)
        )
    )


def create_due(item_id: int, today: date) -> Tarea | None:
    """Crea la tarea que toca y deja lista la fecha siguiente. None si ya no corresponde: otra
    persona la pausó u otro planificador la creó.

    Con el planificador detenido varios días se crea una sola, la de hoy, y se sigue desde aquí.
    """
    item = db.session.get(TareaRecurrente, item_id)
    project = lock_project(item.proyecto)
    db.session.refresh(item)

    if (
        project.solo_lectura
        or not item.en_marcha
        or item.proxima_fecha is None
        or item.proxima_fecha > today
    ):
        return None

    workdays = Workdays()
    actor = SystemActor(
        id=item.usuario_creacion_id, name="TicketNode", context={"recurrente": item.titulo}
    )
    end = workdays.ending(workdays.moved(today, item.plazo + 1))
    task = service.create_task(
        project,
        {
            "titulo": item.titulo,
            "descripcion": item.descripcion,
            # Lo que se desactivó o quien salió del proyecto desde entonces no impide crearla.
            "tipo_id": _if_active(item.tipo),
            "prioridad_id": _if_active(item.prioridad),
            "fecha_inicio": today.isoformat(),
            "fecha_fin": end.isoformat(),
        },
        actor=actor,
        assignee_ids=[
            user.id for user in item.responsables if user.id in participant_ids(project)
        ],
        label_ids=[label.id for label in item.etiquetas],
    )
    task.recurrente_id = item.id
    task.fecha_ocurrencia = today
    item.proxima_fecha = next_date(item, today)
    db.session.flush()

    return task


def _if_active(kind) -> str:
    return str(kind.id) if kind is not None and kind.activo else ""


def first_text(item: TareaRecurrente) -> str:
    """Cuándo se crea la próxima, para decirlo al guardar."""
    day = creation_day(item, Workdays())

    if day is None:
        return "Con esas fechas no queda ninguna por crear."

    if day <= local_day(current_time()):
        return "La primera se crea hoy, en cuanto pase el planificador."

    return f"La próxima se crea el {day.strftime('%d-%m-%Y')}."
