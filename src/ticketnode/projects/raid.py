"""El registro RAID de un proyecto: riesgos, supuestos, problemas y decisiones (EVO-56; docs/06, RN-246
a RN-249).

Cada elemento nace abierto y se cierra diciendo en qué quedó; nunca se borra. Quién puede hacer cada
cosa lo comprueban las rutas. Nada hace commit.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date

from sqlalchemy import case, func, update
from sqlalchemy.orm import joinedload, selectinload

from ..cleaning import normalize_newlines, parse_int, single_line
from ..extensions import db
from ..formatting import local_day
from ..models import (
    ProjectEvent,
    Proyecto,
    ProyectoMiembro,
    RaidState,
    RaidType,
    RegistroRaid,
    User,
)
from ..models.proyecto import FINISHED_PROJECT_STATES
from ..models.registro_raid import (
    HIGH_FROM,
    MAX_RAID_TEXT_LENGTH,
    MAX_RAID_TITLE_LENGTH,
    MEDIUM_FROM,
)
from ..notifications.events import notify_raid_assigned
from ..sla.periods import current_time
from ..tasks.validation import clean_day
from ..tasks.workdays import Workdays
from .base import (
    ProjectDataError,
    ProjectRuleError,
    full_name,
    lock_editable,
    lock_staff,
)
from .history import record_event

E = ProjectEvent

FIELDS = (
    "titulo",
    "detalle",
    "probabilidad",
    "impacto",
    "respuesta",
    "responsable_id",
    "fecha_revision",
)
PAGE_SIZE = 25

# Qué medidas tiene cada tipo.
_MEASURES = {
    RaidType.RIESGO: ("probabilidad", "impacto"),
    RaidType.PROBLEMA: ("impacto",),
}
_MISSING_MEASURE = {
    "probabilidad": "Elige qué tan probable es.",
    "impacto": "Elige cuánto afectaría.",
}


# --- Leer ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class RaidFilters:
    kind: RaidType | None = None
    view: str = "abiertos"


RAID_VIEWS = {
    "abiertos": "Abiertos",
    "revisar": "Por revisar",
    "mios": "A mi cargo",
    "cerrados": "Cerrados",
}


def level_expression():
    """El nivel de un elemento en SQL, como `RegistroRaid.nivel`."""
    score = RegistroRaid.probabilidad * RegistroRaid.impacto

    return case(
        (RegistroRaid.probabilidad.is_(None), RegistroRaid.impacto),
        (score >= HIGH_FROM, 3),
        (score >= MEDIUM_FROM, 2),
        else_=1,
    )


def _open():
    return RegistroRaid.estado == RaidState.ABIERTO.value


def _view_condition(view: str, user: User, today: date):
    return {
        "abiertos": _open(),
        "revisar": _open() & (RegistroRaid.fecha_revision <= today),
        "mios": _open() & (RegistroRaid.responsable_id == user.id),
        "cerrados": ~_open(),
    }[view]


def _by_urgency():
    """Lo más grave primero y, a igual nivel, lo que hay que revisar antes."""
    return (
        level_expression().desc().nulls_last(),
        RegistroRaid.fecha_revision.asc().nulls_last(),
        RegistroRaid.numero.desc(),
    )


def list_raid(project: Proyecto, filters: RaidFilters, page: int, *, user: User, today: date):
    statement = (
        db.select(RegistroRaid)
        .where(
            RegistroRaid.proyecto_id == project.id,
            _view_condition(filters.view, user, today),
        )
        .options(joinedload(RegistroRaid.responsable))
    )

    if filters.kind is not None:
        statement = statement.where(RegistroRaid.tipo == filters.kind.value)

    if filters.view == "cerrados":
        statement = statement.order_by(RegistroRaid.fecha_cierre.desc(), RegistroRaid.id.desc())
    else:
        statement = statement.order_by(*_by_urgency())

    return db.paginate(
        statement, page=page, per_page=PAGE_SIZE, max_per_page=PAGE_SIZE, error_out=False
    )


def raid_counts(
    project: Proyecto, filters: RaidFilters, *, user: User, today: date
) -> tuple[dict[str, int], dict[str, int]]:
    """Cuántos hay de cada tipo en la vista elegida, y en cada vista del tipo elegido. Una sola
    consulta."""
    rows = db.session.execute(
        db.select(
            RegistroRaid.tipo,
            *(
                func.count().filter(_view_condition(view, user, today)).label(view)
                for view in RAID_VIEWS
            ),
        )
        .where(RegistroRaid.proyecto_id == project.id)
        .group_by(RegistroRaid.tipo)
    ).all()
    by_kind = {row.tipo: getattr(row, filters.view) for row in rows}
    chosen = [row for row in rows if filters.kind is None or row.tipo == filters.kind]

    return by_kind, {view: sum(getattr(row, view) for row in chosen) for view in RAID_VIEWS}


def open_threats(project: Proyecto, count: int) -> list[RegistroRaid]:
    """Los riesgos y problemas abiertos, los más graves primero: lo que muestran el Resumen y el
    informe."""
    return list(
        db.session.scalars(
            db.select(RegistroRaid)
            .where(
                RegistroRaid.proyecto_id == project.id,
                _open(),
                RegistroRaid.tipo.in_((RaidType.RIESGO.value, RaidType.PROBLEMA.value)),
            )
            .options(joinedload(RegistroRaid.responsable))
            .order_by(*_by_urgency())
            .limit(count)
        )
    )


def get_raid(project: Proyecto, number: int) -> RegistroRaid | None:
    return db.session.scalar(
        db.select(RegistroRaid).where(
            RegistroRaid.proyecto_id == project.id, RegistroRaid.numero == number
        )
    )


def eligible_people(project: Proyecto, item: RegistroRaid | None = None) -> list[tuple[int, str]]:
    """Quién puede tenerlo a su cargo: quien participa y, si ya lo tiene, también quien no."""
    people = {
        member.usuario_id: full_name(member.usuario)
        for member in project.miembros_vigentes
        if member.usuario.activo
    }

    if item is not None and item.responsable is not None:
        people.setdefault(item.responsable_id, f"{full_name(item.responsable)} (cuenta inactiva)")

    return list(people.items())


# --- Escribir --------------------------------------------------------------------------------


def register_raid(project: Proyecto, kind: str, raw: dict, *, actor: User) -> RegistroRaid:
    """Registra un elemento. Una decisión ya tomada (`tomada`) nace cerrada: lo que queda escrito
    es por qué."""
    kind = RaidType(kind)
    values = _clean(kind, raw)
    taken = kind == RaidType.DECISION and bool(raw.get("tomada"))

    if taken and not values["respuesta"]:
        raise ProjectDataError({"respuesta": "Cuenta por qué se decidió así."})

    lock_editable(project)
    responsible = _responsible(project, values["responsable_id"], None)
    last = db.session.scalar(
        db.select(func.max(RegistroRaid.numero)).where(RegistroRaid.proyecto_id == project.id)
    )
    item = RegistroRaid(
        **values,
        proyecto_id=project.id,
        numero=(last or 0) + 1,
        tipo=kind.value,
        estado=RaidState.ABIERTO.value,
        usuario_creacion_id=actor.id,
        version=1,
    )

    if taken:
        item.estado = RaidState.TOMADO.value
        item.fecha_cierre = current_time()
        item.cerrado_por_usuario_id = actor.id

    db.session.add(item)
    db.session.flush()
    # Su título y sus textos se leen en él: el historial dice con qué medidas empezó.
    measured = [field for field in values if field not in ("titulo", "detalle", "respuesta")]
    _record(E.RAID_REGISTRADO, item, actor, new=_shown(item, measured))

    if responsible is not None and item.abierto:
        notify_raid_assigned(item, actor, responsible)

    return item


def update_raid(
    item: RegistroRaid, raw: dict, *, actor: User, expected_version: int | None
) -> bool:
    """Cambia los datos de uno abierto. `False`, sin historial, si nada cambió."""
    _lock_open(item, expected_version)
    values = _clean(RaidType(item.tipo), raw, current=item)
    changed = {field: v for field, v in values.items() if getattr(item, field) != v}

    if not changed:
        return False

    responsible = None

    if "responsable_id" in changed:
        responsible = _responsible(item.proyecto, changed["responsable_id"], item.responsable_id)

    _apply(item, changed, actor)

    if responsible is not None:
        notify_raid_assigned(item, actor, responsible)

    return True


def close_raid(
    item: RegistroRaid,
    outcome: str | None,
    result: str | None,
    *,
    actor: User,
    expected_version: int | None,
) -> None:
    """Lo cierra diciendo en qué quedó."""
    text = normalize_newlines(result or "").strip()
    problems = {}

    if outcome not in item.clase.outcomes:
        problems["estado"] = "Elige en qué quedó."

    if not text:
        problems["resultado"] = "Cuenta en una o dos frases qué pasó."
    elif len(text) > MAX_RAID_TEXT_LENGTH:
        problems["resultado"] = f"Máximo {MAX_RAID_TEXT_LENGTH} caracteres."

    if problems:
        raise ProjectDataError(problems)

    _lock_open(item, expected_version)
    # La hora se pide antes de cambiar nada: esa consulta escribiría el cierre a medias.
    now = current_time()
    old = item.estado_nombre
    item.estado = RaidState(outcome).value
    item.resultado = text
    item.fecha_cierre = now
    item.cerrado_por_usuario_id = actor.id
    _touch(item, actor)
    _record(
        E.RAID_CERRADO,
        item,
        actor,
        old={"estado": old},
        new={"estado": item.estado_nombre, "resultado": text},
    )


def reopen_raid(item: RegistroRaid, *, actor: User) -> None:
    """Vuelve a abrirlo. En qué había quedado sigue en su historial."""
    lock_editable(item.proyecto, item)

    if item.abierto:
        raise ProjectRuleError(f"{item.nombre} ya está abierto.")

    old = item.estado_nombre
    item.estado = RaidState.ABIERTO.value
    item.resultado = None
    item.fecha_cierre = None
    item.cerrado_por_usuario_id = None

    # Quien lo tenía pudo salir del proyecto mientras estaba cerrado.
    if item.responsable_id not in dict(eligible_people(item.proyecto)):
        item.responsable_id = None

    _touch(item, actor)
    _record(
        E.RAID_REABIERTO, item, actor, old={"estado": old}, new={"estado": item.estado_nombre}
    )


# --- Quien sale del proyecto -----------------------------------------------------------------


def open_raid_of(user: User, project: Proyecto | None = None) -> list[RegistroRaid]:
    """Lo abierto que esa persona tiene a su cargo, en un proyecto o en todos."""
    statement = (
        db.select(RegistroRaid)
        .where(RegistroRaid.responsable_id == user.id, _open())
        .options(joinedload(RegistroRaid.proyecto))
        .order_by(RegistroRaid.proyecto_id, RegistroRaid.numero)
        .execution_options(populate_existing=True)
    )

    if project is not None:
        statement = statement.where(RegistroRaid.proyecto_id == project.id)

    return list(db.session.scalars(statement))


def hand_over_raid(items: Iterable[RegistroRaid], to: User | None, *, actor: User) -> None:
    """Pasa esos elementos a `to` o, con None, los deja sin nadie a cargo. Quien llama ya bloqueó
    el proyecto."""
    for item in items:
        _apply(item, {"responsable_id": None if to is None else to.id}, actor)

        if to is not None:
            notify_raid_assigned(item, actor, to)


# --- El recordatorio de revisión -------------------------------------------------------------


def claim_raid_reviews(today: date) -> list[RegistroRaid]:
    """Lo abierto que hoy toca revisar y todavía no se avisó. Lo marca con la fecha avisada: si se
    elige otra, se vuelve a avisar entonces. Los días no laborales no se avisa a nadie."""
    if not Workdays().works(today):
        return []

    items = list(
        db.session.scalars(
            db.select(RegistroRaid)
            .join(RegistroRaid.proyecto)
            .where(
                _open(),
                RegistroRaid.fecha_revision <= today,
                RegistroRaid.revision_avisada.is_distinct_from(RegistroRaid.fecha_revision),
                Proyecto.fecha_archivado.is_(None),
                Proyecto.estado.not_in([state.value for state in FINISHED_PROJECT_STATES]),
            )
            .options(
                joinedload(RegistroRaid.responsable).joinedload(User.rol),
                joinedload(RegistroRaid.proyecto)
                .selectinload(Proyecto.miembros_vigentes)
                .joinedload(ProyectoMiembro.usuario)
                .joinedload(User.rol),
                selectinload(RegistroRaid.proyecto, Proyecto.grupo),
            )
            .order_by(RegistroRaid.proyecto_id, RegistroRaid.numero)
            # Uno que alguien está cambiando lo recoge la siguiente pasada.
            .with_for_update(skip_locked=True, key_share=True, of=RegistroRaid)
            .execution_options(populate_existing=True)
        )
    )

    # No es un cambio de nadie: ni la versión ni «Modificado» se tocan.
    if items:
        db.session.execute(
            update(RegistroRaid)
            .where(RegistroRaid.id.in_([item.id for item in items]))
            .values(revision_avisada=RegistroRaid.fecha_revision)
            .execution_options(synchronize_session=False)
        )

    return items


# --- Piezas comunes --------------------------------------------------------------------------


def _lock_open(item: RegistroRaid, expected_version: int | None) -> None:
    lock_editable(item.proyecto, item)

    if not item.abierto:
        raise ProjectRuleError(f"{item.nombre} ya está cerrado: vuelve a abrirlo para cambiarlo.")

    if expected_version != item.version:
        raise ProjectRuleError(
            f"Otra persona cambió {item.nombre} mientras lo editabas. Revisa cómo quedó y repite "
            "tu cambio."
        )


def _clean(kind: RaidType, raw: dict, current: RegistroRaid | None = None) -> dict:
    problems: dict[str, str] = {}
    title = single_line(raw.get("titulo"))
    values = {"titulo": title}

    if title is None:
        problems["titulo"] = "Escribe de qué se trata en una frase."
    elif len(title) > MAX_RAID_TITLE_LENGTH:
        problems["titulo"] = f"Máximo {MAX_RAID_TITLE_LENGTH} caracteres."

    for field in ("detalle", "respuesta"):
        text = normalize_newlines(raw.get(field) or "").strip()
        values[field] = text or None

        if len(text) > MAX_RAID_TEXT_LENGTH:
            problems[field] = f"Máximo {MAX_RAID_TEXT_LENGTH} caracteres."

    for field in ("probabilidad", "impacto"):
        values[field] = None

        if field in _MEASURES.get(kind, ()):
            values[field] = parse_int(raw.get(field), maximum=3)

            if values[field] is None:
                problems[field] = _MISSING_MEASURE[field]

    text = raw.get("responsable_id")
    values["responsable_id"] = parse_int(text)

    if text and values["responsable_id"] is None:
        problems["responsable_id"] = "Elige una persona de la lista."

    day = values["fecha_revision"] = clean_day("fecha_revision", raw, problems)

    # Guardar otro dato no obliga a cambiar una fecha que ya pasó.
    if (
        day is not None
        and day < local_day(current_time())
        and (current is None or current.fecha_revision != day)
    ):
        problems["fecha_revision"] = "Elige hoy o un día que venga."

    if problems:
        raise ProjectDataError(problems)

    return values


def _responsible(project: Proyecto, user_id: int | None, current: int | None) -> User | None:
    """La persona elegida, que debe participar en el proyecto."""
    if user_id is None or user_id == current:
        return None

    person = lock_staff([user_id]).get(user_id)

    if person is None or all(m.usuario_id != user_id for m in project.miembros_vigentes):
        raise ProjectDataError(
            {"responsable_id": "Elige entre las personas que participan en el proyecto."}
        )

    return person


def _apply(item: RegistroRaid, changed: dict, actor: User) -> None:
    old = _shown(item, changed)

    for field, value in changed.items():
        setattr(item, field, value)

    _touch(item, actor)
    db.session.expire(item, ["responsable"])
    _record(E.RAID_MODIFICADO, item, actor, old=old, new=_shown(item, changed, empty=True))


def _touch(item: RegistroRaid, actor: User) -> None:
    item.version += 1
    item.mark_modified(actor)
    db.session.flush()


def _shown(item: RegistroRaid, fields: Iterable[str], *, empty: bool = False) -> dict:
    """Los datos como los cuenta el historial, con nombres. Sin `empty`, solo los que tienen algo."""
    shown = {
        "titulo": item.titulo,
        "detalle": item.detalle,
        "respuesta": item.respuesta,
        "probabilidad": item.probabilidad_nombre,
        "impacto": item.impacto_nombre,
        "responsable": full_name(item.responsable) if item.responsable else None,
        "fecha_revision": item.fecha_revision.isoformat() if item.fecha_revision else None,
    }
    names = [field.removesuffix("_id") for field in fields]

    return {name: shown[name] for name in names if empty or shown[name] is not None}


def _record(event: ProjectEvent, item: RegistroRaid, actor: User, *, old=None, new=None) -> None:
    record_event(event, project=item.proyecto, actor=actor, raid=item, old=old, new=new)
