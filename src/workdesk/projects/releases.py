"""Las versiones de un proyecto y sus notas (docs/06, RN-216 a RN-218).

Una versión reúne tareas y se publica una sola vez. Sus notas se generan con las tareas hechas,
agrupadas por su tipo, y se pueden corregir antes de publicarla; después no cambian. Quién puede
hacer cada cosa lo comprueban las rutas. Nada hace commit.
"""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date

from sqlalchemy import case, func
from sqlalchemy.orm import joinedload

from ..cleaning import normalize_newlines, single_line
from ..extensions import db
from ..models import (
    EstadoTareaProyecto,
    ProjectEvent,
    Proyecto,
    ReleaseState,
    Tarea,
    TareaTicket,
    TaskCategory,
    Ticket,
    User,
    VersionProyecto,
)
from ..models.tarea import FINISHED_CATEGORIES
from ..models.tipo_tarea import MILESTONE_CODE
from ..models.version_proyecto import (
    MAX_RELEASE_DESCRIPTION_LENGTH,
    MAX_RELEASE_NAME_LENGTH,
    MAX_RELEASE_NOTES_LENGTH,
)
from ..notifications.events import notify_fix_released
from ..tasks.queries import ROW_OPTIONS
from ..tasks.releases import put_in_release
from ..tasks.validation import clean_day
from .base import (
    ProjectDataError,
    ProjectRuleError,
    count_tasks,
    flush_unique,
    lock_editable,
)
from .history import record_event

E = ProjectEvent

FIELDS = ("nombre", "descripcion", "fecha_prevista")
MAX_PLANNED = 20

_FINISHED = [category.value for category in FINISHED_CATEGORIES]

# En qué apartado de las notas va cada tipo, en su orden. Los demás van con su propio nombre.
_SECTIONS = {
    "EPICA": "Novedades",
    "HISTORIA": "Novedades",
    "MEJORA": "Mejoras",
    "ERROR": "Errores corregidos",
}
_SECTION_ORDER = tuple(dict.fromkeys(_SECTIONS.values()))
OTHER_SECTION = "Otros cambios"


# --- Leer ------------------------------------------------------------------------------------


def list_releases(project: Proyecto) -> list[VersionProyecto]:
    """Las que no se descartaron: las planificadas por su fecha y las publicadas, de la última a
    la primera."""
    planned = case((VersionProyecto.estado == ReleaseState.PLANIFICADA, 0), else_=1)

    return list(
        db.session.scalars(
            db.select(VersionProyecto)
            .where(
                VersionProyecto.proyecto_id == project.id,
                VersionProyecto.estado != ReleaseState.DESCARTADA,
            )
            .order_by(
                planned,
                VersionProyecto.fecha_terminada.desc(),
                VersionProyecto.fecha_prevista.asc().nulls_last(),
                VersionProyecto.numero,
            )
            # Lo que la página ya había leído pudo cambiar mientras se esperaba el bloqueo.
            .execution_options(populate_existing=True)
        )
    )


def planned_releases(project: Proyecto) -> list[VersionProyecto]:
    """Las que admiten tareas."""
    return [release for release in list_releases(project) if release.planificada]


def get_release(project: Proyecto, number: int) -> VersionProyecto | None:
    return db.session.scalar(
        db.select(VersionProyecto).where(
            VersionProyecto.proyecto_id == project.id, VersionProyecto.numero == number
        )
    )


@dataclass(frozen=True)
class ReleaseLoad:
    """Cuántas tareas tiene una versión, sin contar lo cancelado."""

    tasks: int = 0
    done: int = 0

    @property
    def percent(self) -> int:
        return self.done * 100 // self.tasks if self.tasks else 0


def release_loads(releases: Iterable[VersionProyecto]) -> dict[int, ReleaseLoad]:
    """La carga de cada versión, por su id, con una sola consulta."""
    ids = [release.id for release in releases]
    loads = dict.fromkeys(ids, ReleaseLoad())

    if ids:
        rows = db.session.execute(
            db.select(
                Tarea.version_proyecto_id,
                func.count(),
                func.count().filter(EstadoTareaProyecto.categoria == TaskCategory.HECHA),
            )
            .join(EstadoTareaProyecto, EstadoTareaProyecto.id == Tarea.estado_id)
            .where(
                Tarea.version_proyecto_id.in_(ids),
                EstadoTareaProyecto.categoria != TaskCategory.CANCELADA,
            )
            .group_by(Tarea.version_proyecto_id)
        )
        loads |= {release_id: ReleaseLoad(*numbers) for release_id, *numbers in rows}

    return loads


def release_tasks(release: VersionProyecto) -> list[Tarea]:
    """Todas sus tareas: primero lo que falta y después lo terminado."""
    finished = case((EstadoTareaProyecto.categoria.in_(_FINISHED), 1), else_=0)

    return list(
        db.session.scalars(
            db.select(Tarea)
            .join(EstadoTareaProyecto, EstadoTareaProyecto.id == Tarea.estado_id)
            .where(Tarea.version_proyecto_id == release.id)
            .options(*ROW_OPTIONS)
            .order_by(finished, Tarea.orden_backlog, Tarea.id)
            # Lo que la página ya había leído pudo cambiar mientras se esperaba el bloqueo.
            .execution_options(populate_existing=True)
        )
    )


def unfinished(tasks: Iterable[Tarea]) -> list[Tarea]:
    return [task for task in tasks if not task.terminada]


# --- Notas -----------------------------------------------------------------------------------


def generated_notes(tasks: Iterable[Tarea]) -> str:
    """Las notas que salen de las tareas hechas. Vacío si todavía no hay ninguna.

    Un título puede empezar con «#» o «-», pero siempre va detrás del guion de su línea: no se
    confunde con un apartado."""
    sections: dict[str, list[str]] = defaultdict(list)

    for task in sorted(tasks, key=lambda t: t.public_id):
        kind = task.tipo
        code = None if kind is None else kind.codigo

        # Un hito marca una fecha: no es algo que cambie para quien usa el sistema.
        if task.estado.categoria != TaskCategory.HECHA or code == MILESTONE_CODE:
            continue

        # «Tarea» no le dice nada a quien lee las notas.
        plain = kind is None or code == "TAREA"
        section = _SECTIONS.get(code) or (OTHER_SECTION if plain else kind.nombre)
        sections[section].append(f"- {task.titulo} ({task.codigo})")

    ordered = sorted(sections, key=_section_order)

    return "\n\n".join("\n".join([f"## {name}", *sections[name]]) for name in ordered)


def _section_order(name: str) -> tuple:
    if name in _SECTION_ORDER:
        return (0, _SECTION_ORDER.index(name), "")

    return (2, 0, "") if name == OTHER_SECTION else (1, 0, name.lower())


def release_notes(release: VersionProyecto, tasks: Iterable[Tarea]) -> str:
    """Lo que se escribió o, mientras no se corrijan, las generadas."""
    return release.notas or generated_notes(tasks)


def note_blocks(text: str) -> list[tuple[str, list[str]]]:
    """Las notas en partes para mostrarlas: `("titulo" | "lista" | "texto", líneas)`. Solo se
    entienden los apartados («## ») y las listas («- »); lo demás se muestra tal cual."""
    blocks: list[tuple[str, list[str]]] = []
    open_block = None

    for line in map(str.strip, text.split("\n")):
        if not line:
            open_block = None
            continue

        kind, content = "texto", line

        if line.startswith("#") and line.lstrip("#").startswith(" "):
            kind, content = "titulo", line.lstrip("#").strip()
        elif line.startswith(("- ", "* ")):
            kind, content = "lista", line[2:].strip()

        if kind == open_block and kind != "titulo":
            blocks[-1][1].append(content)
        else:
            blocks.append((kind, [content]))

        open_block = kind

    return blocks


def exported_notes(release: VersionProyecto, notes: str, published: date | None) -> str:
    """El texto de las notas para llevarlo a otra parte, con su encabezado."""
    head = [f"# {release.proyecto.nombre} {release.nombre}"]

    if published is not None:
        head.append(f"Publicada el {published:%d-%m-%Y}.")

    if release.descripcion:
        head.append(release.descripcion)

    return "\n\n".join([*head, notes]) + "\n"


def save_notes(
    release: VersionProyecto, text: str | None, *, actor: User, expected_version: int | None
) -> bool:
    """Guarda las notas corregidas; con None vuelven a generarse. `False` si nada cambió."""
    _open(release)
    _require_planned(release, "sus notas ya no cambian")
    _check_version(release, expected_version)

    if text is not None:
        text = normalize_newlines(text).strip()

        if not text:
            raise ProjectDataError(
                {"notas": "Escribe las notas, o vuelve a generarlas con las tareas hechas."}
            )

        if len(text) > MAX_RELEASE_NOTES_LENGTH:
            raise ProjectDataError({"notas": f"Máximo {MAX_RELEASE_NOTES_LENGTH} caracteres."})

        # Guardar las generadas sin tocarlas no las congela: siguen al día con las tareas.
        if release.notas is None and text == generated_notes(release_tasks(release)):
            return False

    if text == release.notas:
        return False

    release.notas = text
    _touch(release, actor)
    _record(E.VERSION_MODIFICADA, release, actor, new={"notas": "actualizadas"})

    return True


# --- Crear y editar --------------------------------------------------------------------------


def create_release(project: Proyecto, raw: dict, *, actor: User) -> VersionProyecto:
    values = _clean(raw)
    lock_editable(project)
    _require_releases(project)

    if len(planned_releases(project)) >= MAX_PLANNED:
        raise ProjectRuleError(
            f"Ya hay {MAX_PLANNED} versiones planificadas: publica o descarta alguna."
        )

    release = VersionProyecto(
        **values,
        proyecto_id=project.id,
        numero=_last_number(project) + 1,
        estado=ReleaseState.PLANIFICADA.value,
        usuario_creacion_id=actor.id,
    )

    with db.session.begin_nested():
        db.session.add(release)
        _flush_name()

    _record(E.VERSION_CREADA, release, actor, new=_shown(values))

    return release


def update_release(
    release: VersionProyecto, raw: dict, *, actor: User, expected_version: int | None
) -> bool:
    """Cambia los datos. `False`, sin historial, si nada cambió."""
    _open(release)
    _require_planned(release, "sus datos ya no cambian")
    _check_version(release, expected_version)
    values = _clean(raw)
    changed = {field: v for field, v in values.items() if getattr(release, field) != v}

    if not changed:
        return False

    # El nombre dice de cuál se trata, también cuando es lo que cambia.
    old = {"version": release.nombre} | _shown({f: getattr(release, f) for f in changed})

    with db.session.begin_nested():
        for field, value in changed.items():
            setattr(release, field, value)

        release.version += 1
        release.mark_modified(actor)
        _flush_name()

    record_event(
        E.VERSION_MODIFICADA,
        project=release.proyecto,
        actor=actor,
        old=old,
        new={"version": release.nombre} | _shown(changed),
    )

    return True


def _clean(raw: dict) -> dict:
    problems: dict[str, str] = {}
    name = single_line(raw.get("nombre"))
    description = single_line(raw.get("descripcion"))

    if name is None:
        problems["nombre"] = "Escribe el nombre de la versión, por ejemplo 1.3."
    elif len(name) > MAX_RELEASE_NAME_LENGTH:
        problems["nombre"] = f"Máximo {MAX_RELEASE_NAME_LENGTH} caracteres."

    if description and len(description) > MAX_RELEASE_DESCRIPTION_LENGTH:
        problems["descripcion"] = f"Máximo {MAX_RELEASE_DESCRIPTION_LENGTH} caracteres."

    planned = clean_day("fecha_prevista", raw, problems)

    if problems:
        raise ProjectDataError(problems)

    return {"nombre": name, "descripcion": description, "fecha_prevista": planned}


def _flush_name() -> None:
    flush_unique(
        "uq_versiones_proyecto_nombre", {"nombre": "El proyecto ya tiene una versión con ese nombre."}
    )


# --- Publicar y descartar --------------------------------------------------------------------


def publish_blocker(release: VersionProyecto, load: ReleaseLoad) -> str | None:
    """Por qué no se puede publicar, o None si se puede."""
    if not release.planificada:
        return f"La versión {release.nombre} ya está {release.estado_nombre.lower()}."

    if load.done == 0:
        return f"La versión {release.nombre} no tiene tareas hechas: todavía no hay qué publicar."

    return None


def publish_release(release: VersionProyecto, target_id: int | None, *, actor: User) -> int:
    """La publica con las notas de ese momento y lleva lo que quedó sin terminar a otra versión
    planificada o, con 0, a ninguna. Avisa a quienes atienden los tickets que esperaban algo de
    ella. Devuelve cuántas tareas pasaron."""
    _open(release)
    _require_releases(release.proyecto)
    tasks = release_tasks(release)
    blocker = publish_blocker(release, release_loads([release])[release.id])

    if blocker is not None:
        raise ProjectRuleError(blocker)

    pending = unfinished(tasks)
    target = _destination(release, target_id) if pending else None
    # Solo con hitos hechos no hay nada que contar.
    notes = release_notes(release, tasks) or "Sin cambios que contar."
    _move_out(pending, target, actor)
    release.notas = notes
    _finish(release, ReleaseState.PUBLICADA, actor)
    _record(
        E.VERSION_PUBLICADA,
        release,
        actor,
        new={
            "completado": count_tasks(
                sum(t.estado.categoria == TaskCategory.HECHA for t in tasks), one="1"
            )
        }
        | (
            {
                "sin_terminar": [task.codigo for task in pending],
                "destino": "Sin versión" if target is None else target.nombre,
            }
            if pending
            else {}
        ),
    )
    notify_fix_released(_waiting_tickets(release), actor)

    return len(pending)


def discard_release(release: VersionProyecto, *, actor: User) -> int:
    """Descarta una que no se publicó: sus tareas quedan sin versión. Devuelve cuántas."""
    _open(release)
    _require_planned(release, "no se puede descartar")
    tasks = release_tasks(release)
    _move_out(tasks, None, actor)
    _finish(release, ReleaseState.DESCARTADA, actor)
    _record(E.VERSION_DESCARTADA, release, actor)

    return len(tasks)


def _destination(release: VersionProyecto, target_id: int | None) -> VersionProyecto | None:
    if target_id == 0:
        return None

    for other in planned_releases(release.proyecto):
        if other.id == target_id and other.id != release.id:
            return other

    raise ProjectRuleError("Elige a dónde pasa lo que quedó sin terminar.")


def _move_out(tasks: list[Tarea], target: VersionProyecto | None, actor: User) -> None:
    if not tasks:
        return

    put_in_release(tasks, target, actor=actor)

    # Un «Deshacer» de antes ya no vale.
    for task in tasks:
        task.version += 1
        task.mark_modified(actor)


def _waiting_tickets(release: VersionProyecto) -> list[Ticket]:
    """Los tickets vinculados a una tarea hecha de la versión."""
    done = (
        db.select(TareaTicket.ticket_id)
        .join(Tarea, Tarea.id == TareaTicket.tarea_id)
        .join(EstadoTareaProyecto, EstadoTareaProyecto.id == Tarea.estado_id)
        .where(
            Tarea.version_proyecto_id == release.id,
            EstadoTareaProyecto.categoria == TaskCategory.HECHA,
            TareaTicket.fecha_desvinculo.is_(None),
        )
    )

    return list(
        db.session.scalars(
            db.select(Ticket)
            .where(Ticket.id.in_(done))
            .options(joinedload(Ticket.estado))
            .order_by(Ticket.id)
        )
    )


# --- Piezas comunes --------------------------------------------------------------------------


def _open(release: VersionProyecto) -> None:
    lock_editable(release.proyecto, release)


def _require_releases(project: Proyecto) -> None:
    if not project.usa_versiones:
        raise ProjectRuleError("Solo los proyectos Scrum y Kanban publican versiones.")


def _require_planned(release: VersionProyecto, consequence: str) -> None:
    if not release.planificada:
        raise ProjectRuleError(
            f"La versión {release.nombre} ya está {release.estado_nombre.lower()}: {consequence}."
        )


def _check_version(release: VersionProyecto, expected: int | None) -> None:
    if release.version != expected:
        raise ProjectRuleError(
            "Otra persona cambió esta versión mientras la editabas. No se guardó nada: revisa los "
            "datos actuales y vuelve a intentarlo."
        )


def _touch(release: VersionProyecto, actor: User) -> None:
    release.version += 1
    release.mark_modified(actor)
    db.session.flush()


def _finish(release: VersionProyecto, state: ReleaseState, actor: User) -> None:
    release.estado = state.value
    release.fecha_terminada = func.now()
    release.terminada_por_usuario_id = actor.id
    _touch(release, actor)


def _last_number(project: Proyecto) -> int:
    return (
        db.session.scalar(
            db.select(func.max(VersionProyecto.numero)).where(
                VersionProyecto.proyecto_id == project.id
            )
        )
        or 0
    )


def _record(
    event: ProjectEvent, release: VersionProyecto, actor: User, *, new: dict | None = None
) -> None:
    record_event(
        event,
        project=release.proyecto,
        actor=actor,
        new={"version": release.nombre} | (new or {}),
    )


def _shown(values: dict) -> dict:
    """Los valores como los guarda el historial, sin el nombre, que ya va aparte."""
    return {
        field: value.isoformat() if isinstance(value, date) else value
        for field, value in values.items()
        if field != "nombre"
    }
