"""Los sprints de un proyecto Scrum: crearlos, iniciarlos, cerrarlos y descartarlos
(docs/06, RN-211 y RN-213).

Las tareas entran y salen con `tasks/sprints.py`. Quién puede hacer cada cosa lo comprueban las
rutas. Nada hace commit.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import case, func

from ..cleaning import normalize_newlines, single_line
from ..extensions import db
from ..formatting import format_number, local_day
from ..models import (
    EstadoTareaProyecto,
    ProjectEvent,
    Proyecto,
    Sprint,
    SprintState,
    Tarea,
    TareaSprint,
    TaskCategory,
    TipoTarea,
    User,
)
from ..models.sprint import (
    MAX_SPRINT_DAYS,
    MAX_SPRINT_GOAL_LENGTH,
    MAX_SPRINT_NAME_LENGTH,
)
from ..models.tarea import FINISHED_CATEGORIES
from ..models.tipo_tarea import MILESTONE_CODE
from ..sla.periods import current_time
from ..tasks.sprints import BACKLOG, put_in_sprint
from ..tasks.validation import clean_amount, clean_day
from ..tasks.workdays import Workdays
from .base import ProjectDataError, ProjectRuleError, count_tasks, lock_editable
from .history import record_event

E = ProjectEvent

FIELDS = ("nombre", "objetivo", "fecha_inicio", "fecha_fin", "capacidad")
# Planificar más allá no sirve: el backlog ya dice en qué orden sigue el trabajo.
MAX_PLANNED = 10
# El largo que se propone para el primero; los demás copian el del anterior.
USUAL_DAYS = 14

_FINISHED = [category.value for category in FINISHED_CATEGORIES]


# --- Leer ------------------------------------------------------------------------------------


def list_sprints(project: Proyecto) -> list[Sprint]:
    """Los que no se descartaron: el activo, los planificados por su fecha y los cerrados, del
    último al primero."""
    order = case({SprintState.ACTIVO: 0, SprintState.PLANIFICADO: 1}, value=Sprint.estado, else_=2)
    planned = case((Sprint.estado == SprintState.PLANIFICADO, Sprint.fecha_inicio))

    return list(
        db.session.scalars(
            db.select(Sprint)
            .where(Sprint.proyecto_id == project.id, Sprint.estado != SprintState.DESCARTADO)
            .order_by(
                order,
                planned.asc().nulls_last(),
                Sprint.fecha_terminado.desc().nulls_last(),
                Sprint.numero,
            )
            # Lo que la página ya había leído pudo cambiar mientras se esperaba el bloqueo.
            .execution_options(populate_existing=True)
        )
    )


def open_sprints(project: Proyecto) -> list[Sprint]:
    """Los que admiten tareas, el activo primero."""
    return [sprint for sprint in list_sprints(project) if sprint.abierto]


def active_sprint(project: Proyecto) -> Sprint | None:
    return db.session.scalar(
        db.select(Sprint).where(
            Sprint.proyecto_id == project.id, Sprint.estado == SprintState.ACTIVO
        )
    )


def get_sprint(project: Proyecto, number: int) -> Sprint | None:
    return db.session.scalar(
        db.select(Sprint).where(Sprint.proyecto_id == project.id, Sprint.numero == number)
    )


@dataclass(frozen=True)
class SprintLoad:
    """Cuánto trabajo tiene un sprint, sin contar lo cancelado."""

    tasks: int = 0
    done: int = 0
    amount: Decimal = Decimal(0)
    done_amount: Decimal = Decimal(0)
    # Las que falta estimar. Un hito no se estima.
    unestimated: int = 0

    @property
    def pending(self) -> int:
        return self.tasks - self.done

    def excess(self, sprint: Sprint) -> Decimal | None:
        """Cuánto pasa de la capacidad del sprint, o None si cabe o no se indicó ninguna."""
        if sprint.capacidad is None or self.amount <= sprint.capacidad:
            return None

        return self.amount - sprint.capacidad


def sprint_loads(sprints: Iterable[Sprint]) -> dict[int, SprintLoad]:
    """La carga de cada sprint, por su id, con una sola consulta. Una tarea sin estimar suma cero."""
    ids = [sprint.id for sprint in sprints]
    loads = dict.fromkeys(ids, SprintLoad())

    if ids:
        done = EstadoTareaProyecto.categoria == TaskCategory.HECHA
        rows = db.session.execute(
            db.select(
                TareaSprint.sprint_id,
                func.count(),
                func.count().filter(done),
                func.coalesce(func.sum(Tarea.estimacion), 0),
                func.coalesce(func.sum(Tarea.estimacion).filter(done), 0),
                func.count().filter(
                    Tarea.estimacion.is_(None),
                    TipoTarea.codigo.is_distinct_from(MILESTONE_CODE),
                ),
            )
            .join(Tarea, Tarea.id == TareaSprint.tarea_id)
            .join(EstadoTareaProyecto, EstadoTareaProyecto.id == Tarea.estado_id)
            .outerjoin(TipoTarea, TipoTarea.id == Tarea.tipo_id)
            .where(
                TareaSprint.sprint_id.in_(ids),
                TareaSprint.fecha_fin.is_(None),
                EstadoTareaProyecto.categoria != TaskCategory.CANCELADA,
            )
            .group_by(TareaSprint.sprint_id)
        )
        loads |= {sprint_id: SprintLoad(*numbers) for sprint_id, *numbers in rows}

    return loads


def sprint_load(sprint: Sprint) -> SprintLoad:
    return sprint_loads([sprint])[sprint.id]


def unfinished_tasks(sprint: Sprint) -> list[Tarea]:
    """Las que hay que mover al cerrarlo, en el orden del backlog."""
    return list(
        db.session.scalars(
            db.select(Tarea)
            .join(TareaSprint, TareaSprint.tarea_id == Tarea.id)
            .join(EstadoTareaProyecto, EstadoTareaProyecto.id == Tarea.estado_id)
            .where(
                TareaSprint.sprint_id == sprint.id,
                TareaSprint.fecha_fin.is_(None),
                EstadoTareaProyecto.categoria.not_in(_FINISHED),
            )
            .order_by(Tarea.orden_backlog, Tarea.id)
            # Lo que la página ya había leído pudo cambiar mientras se esperaba el bloqueo.
            .execution_options(populate_existing=True)
        )
    )


# --- Crear y editar --------------------------------------------------------------------------


def suggested_data(project: Proyecto) -> dict[str, str]:
    """Con qué empieza el formulario de uno nuevo: a continuación del último, con su mismo largo
    y su misma capacidad."""
    known = [sprint for sprint in list_sprints(project) if sprint.fecha_fin is not None]
    last = max(known, key=lambda sprint: sprint.fecha_fin, default=None)
    today = local_day(current_time())
    workdays = Workdays()
    length = timedelta(days=USUAL_DAYS)

    if last is None:
        start = workdays.starting(today)
    else:
        start = workdays.starting(max(last.fecha_fin + timedelta(days=1), today))
        # De lunes a viernes de la semana siguiente son 12 días; con el fin de semana, 14.
        weeks = (last.fecha_fin - last.fecha_inicio).days // 7 + 1
        length = timedelta(days=min(weeks * 7, MAX_SPRINT_DAYS))

    return {
        "nombre": f"Sprint {_last_number(project) + 1}",
        "fecha_inicio": start.isoformat(),
        "fecha_fin": max(start, workdays.ending(start + length)).isoformat(),
        "capacidad": "" if last is None or last.capacidad is None else format_number(last.capacidad),
    }


def create_sprint(project: Proyecto, raw: dict, *, actor: User) -> Sprint:
    values = _clean(raw)
    lock_editable(project)
    require_sprints(project)
    planned = sum(sprint.planificado for sprint in open_sprints(project))

    if planned >= MAX_PLANNED:
        raise ProjectRuleError(
            f"Ya hay {MAX_PLANNED} sprints planificados: inicia o descarta alguno."
        )

    sprint = Sprint(
        **values,
        proyecto_id=project.id,
        numero=_last_number(project) + 1,
        estado=SprintState.PLANIFICADO.value,
        usuario_creacion_id=actor.id,
    )
    db.session.add(sprint)
    db.session.flush()
    _record(E.SPRINT_CREADO, sprint, actor, new=_shown(values))

    return sprint


def update_sprint(sprint: Sprint, raw: dict, *, actor: User, expected_version: int | None) -> bool:
    """Cambia los datos. `False`, sin historial, si nada cambió."""
    _open(sprint)

    if not sprint.abierto:
        raise ProjectRuleError(f"{sprint.nombre} ya terminó: no se puede cambiar.")

    if sprint.version != expected_version:
        raise ProjectRuleError(
            "Otra persona cambió este sprint mientras lo editabas. No se guardó nada: revisa los "
            "datos actuales y vuelve a intentarlo."
        )

    values = _clean(raw, dates_required=sprint.activo)
    changed = {field: v for field, v in values.items() if getattr(sprint, field) != v}

    if not changed:
        return False

    # El nombre dice de cuál se trata, también cuando es lo que cambia.
    old = {"sprint": sprint.nombre} | _shown({field: getattr(sprint, field) for field in changed})

    for field, value in changed.items():
        setattr(sprint, field, value)

    _touch(sprint, actor)
    record_event(
        E.SPRINT_MODIFICADO,
        project=sprint.proyecto,
        actor=actor,
        old=old,
        new={"sprint": sprint.nombre} | _shown(changed),
    )

    return True


def require_sprints(project: Proyecto) -> None:
    if not project.usa_sprints:
        raise ProjectRuleError("Solo los proyectos Scrum se organizan en sprints.")


def _clean(raw: dict, *, dates_required: bool = False) -> dict:
    problems: dict[str, str] = {}
    name = single_line(raw.get("nombre"))
    goal = normalize_newlines(raw.get("objetivo") or "").strip() or None

    if name is None:
        problems["nombre"] = "Escribe el nombre del sprint."
    elif len(name) > MAX_SPRINT_NAME_LENGTH:
        problems["nombre"] = f"Máximo {MAX_SPRINT_NAME_LENGTH} caracteres."

    if goal and len(goal) > MAX_SPRINT_GOAL_LENGTH:
        problems["objetivo"] = f"Máximo {MAX_SPRINT_GOAL_LENGTH} caracteres."

    start, end = (clean_day(field, raw, problems) for field in ("fecha_inicio", "fecha_fin"))
    capacity = clean_amount("capacidad", raw, problems)

    if not problems.keys() & {"fecha_inicio", "fecha_fin"}:
        problems |= _date_problems(start, end, dates_required)

    if problems:
        raise ProjectDataError(problems)

    return {
        "nombre": name,
        "objetivo": goal,
        "fecha_inicio": start,
        "fecha_fin": end,
        "capacidad": capacity,
    }


def _date_problems(start: date | None, end: date | None, required: bool) -> dict[str, str]:
    if start is None and end is None:
        return (
            {"fecha_inicio": "Un sprint en curso necesita sus dos fechas."} if required else {}
        )

    if start is None or end is None:
        missing = "fecha_inicio" if start is None else "fecha_fin"

        return {missing: "Escribe las dos fechas o ninguna."}

    if end < start:
        return {"fecha_fin": "El término no puede ser anterior al inicio."}

    if (end - start).days >= MAX_SPRINT_DAYS:
        return {"fecha_fin": f"Un sprint dura {MAX_SPRINT_DAYS} días como máximo."}

    return {}


# --- Iniciar, cerrar y descartar -------------------------------------------------------------


def start_blocker(sprint: Sprint, load: SprintLoad, today: date | None = None) -> str | None:
    """Por qué no se puede iniciar, o None si se puede. `today` lo fija la demostración."""
    if not sprint.planificado:
        return f"{sprint.nombre} está {sprint.estado_nombre.lower()}: ya no se puede iniciar."

    current = active_sprint(sprint.proyecto)

    if current is not None:
        return f"Primero hay que cerrar {current.nombre}: solo hay un sprint activo a la vez."

    if sprint.fecha_inicio is None:
        return f"{sprint.nombre} no tiene fechas: agrégalas para poder iniciarlo."

    if sprint.fecha_fin < (today or local_day(current_time())):
        return f"El término de {sprint.nombre} ya pasó: cambia sus fechas para poder iniciarlo."

    if load.pending == 0:
        return f"{sprint.nombre} no tiene tareas por hacer: elige primero qué se hará en él."

    return None


def start_sprint(sprint: Sprint, *, actor: User, today: date | None = None) -> None:
    _open(sprint)
    require_sprints(sprint.proyecto)
    load = sprint_load(sprint)
    blocker = start_blocker(sprint, load, today)

    if blocker is not None:
        raise ProjectRuleError(blocker)

    sprint.estado = SprintState.ACTIVO.value
    sprint.fecha_iniciado = func.now()
    sprint.iniciado_por_usuario_id = actor.id
    sprint.comprometido = load.amount
    _touch(sprint, actor)
    _record(
        E.SPRINT_INICIADO,
        sprint,
        actor,
        new=_shown({"fecha_inicio": sprint.fecha_inicio, "fecha_fin": sprint.fecha_fin})
        | _amounts(load.tasks, load.amount, "comprometido"),
    )


def close_sprint(sprint: Sprint, target_id: int | None, *, actor: User) -> int:
    """Lo cierra y lleva lo que quedó sin terminar a otro sprint planificado o, con 0, al backlog.
    Devuelve cuántas tareas pasaron."""
    _open(sprint)

    if not sprint.activo:
        raise ProjectRuleError(f"{sprint.nombre} no está activo: no se puede cerrar.")

    pending = unfinished_tasks(sprint)
    target = _destination(sprint, target_id) if pending else None
    load = sprint_load(sprint)
    _move_out(pending, target, actor, pending=True)
    sprint.estado = SprintState.CERRADO.value
    sprint.completado = load.done_amount
    _finish(sprint, actor)
    moved = (
        {
            "sin_terminar": [task.codigo for task in pending],
            "destino": BACKLOG if target is None else target.nombre,
        }
        if pending
        else {}
    )
    _record(
        E.SPRINT_CERRADO,
        sprint,
        actor,
        new=_amounts(load.done, load.done_amount, "completado") | moved,
    )

    return len(pending)


def discard_sprint(sprint: Sprint, *, actor: User) -> int:
    """Descarta uno que no empezó: sus tareas vuelven al backlog. Devuelve cuántas."""
    _open(sprint)

    if not sprint.planificado:
        raise ProjectRuleError(f"{sprint.nombre} ya empezó: no se puede descartar.")

    # También las que se terminaron o cancelaron sin que el sprint empezara.
    tasks = db.session.scalars(
        db.select(Tarea)
        .join(TareaSprint, TareaSprint.tarea_id == Tarea.id)
        .where(TareaSprint.sprint_id == sprint.id, TareaSprint.fecha_fin.is_(None))
        .execution_options(populate_existing=True)
    ).all()
    _move_out(tasks, None, actor)
    sprint.estado = SprintState.DESCARTADO.value
    _finish(sprint, actor)
    _record(E.SPRINT_DESCARTADO, sprint, actor)

    return len(tasks)


def _destination(sprint: Sprint, target_id: int | None) -> Sprint | None:
    if target_id == 0:
        return None

    for other in open_sprints(sprint.proyecto):
        if other.id == target_id and other.id != sprint.id:
            return other

    raise ProjectRuleError("Elige a dónde pasa lo que quedó sin terminar.")


def _move_out(
    tasks: list[Tarea], target: Sprint | None, actor: User, *, pending: bool = False
) -> None:
    if not tasks:
        return

    put_in_sprint(tasks, target, actor=actor, pending=pending)

    # Un «Deshacer» de antes ya no vale.
    for task in tasks:
        task.version += 1
        task.mark_modified(actor)


# --- Piezas comunes --------------------------------------------------------------------------


def _open(sprint: Sprint) -> None:
    lock_editable(sprint.proyecto, sprint)


def _touch(sprint: Sprint, actor: User) -> None:
    sprint.version += 1
    sprint.mark_modified(actor)
    db.session.flush()


def _finish(sprint: Sprint, actor: User) -> None:
    sprint.fecha_terminado = func.now()
    sprint.terminado_por_usuario_id = actor.id
    _touch(sprint, actor)


def _last_number(project: Proyecto) -> int:
    return (
        db.session.scalar(
            db.select(func.max(Sprint.numero)).where(Sprint.proyecto_id == project.id)
        )
        or 0
    )


def _record(event: ProjectEvent, sprint: Sprint, actor: User, *, new: dict | None = None) -> None:
    record_event(
        event,
        project=sprint.proyecto,
        actor=actor,
        new={"sprint": sprint.nombre} | (new or {}),
    )


def _shown(values: dict) -> dict:
    """Los valores como los guarda el historial, sin los que no se indicaron."""
    shown = {}

    for field, value in values.items():
        if field == "nombre":
            continue

        if isinstance(value, date):
            value = value.isoformat()
        elif isinstance(value, Decimal):
            value = format_number(value)

        shown[field] = value

    return shown


def _amounts(tasks: int, amount: Decimal, name: str) -> dict:
    return {name: f"{count_tasks(tasks, one='1')}, {format_number(Decimal(amount))} puntos"}
