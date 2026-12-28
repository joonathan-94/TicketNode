"""El motor de las reglas de un proyecto (EVO-57; docs/06, RN-250 a RN-254).

`service.py` avisa aquí de cada suceso (`after_change`) con el proyecto ya bloqueado, y todo queda en
la misma transacción que el cambio de la persona. Las acciones usan los servicios de siempre, con el
sistema como autor (`system_actor.py`): sus reglas valen igual y el historial dice qué regla fue.

**Nunca da vueltas.** Lo que hace una regla puede poner en marcha otras: es la misma cadena. En una
cadena, cada regla actúa una sola vez y no actúan más de `MAX_RUNS`.

**Nunca estorba.** Una acción que no se puede hacer se anota con su motivo, y ni las demás ni el
cambio de la persona se deshacen.

Las tareas que vencen no las cambia nadie: las busca el planificador (`run_overdue_rules`), que
actúa una vez por regla, tarea y fecha de término. Nada de aquí hace commit.
"""

from collections import deque
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import date

from flask import g, has_request_context
from sqlalchemy import func

from ..extensions import db
from ..models import (
    Automatizacion,
    CampoPersonalizado,
    EjecucionAutomatizacion,
    EstadoTareaProyecto,
    Etiqueta,
    Proyecto,
    RuleEvent,
    RuleNotice,
    RuleSprint,
    SprintState,
    Tarea,
    TareaEtiqueta,
    User,
    ValorCampo,
)
from ..models.tarea import FINISHED_CATEGORIES
from ..notifications.events import (
    notify_rule,
    notify_tasks_assigned,
    notify_tasks_state,
    rule_notice_people,
)
from ..projects.base import ProjectRuleError, full_name, lock_project
from ..projects.queries import editable_project_condition
from ..projects.rules import action_texts, participant_ids, switched_on
from ..projects.sprints import open_sprints
from ..system_actor import SystemActor
from . import service
from .queries import ROW_OPTIONS, followed_by_person, followers
from .sprints import sprint_blocker
from .validation import current_raw

# Cuántas reglas pueden actuar por un mismo cambio.
MAX_RUNS = 10
LIMIT_REACHED = f"Ya habían actuado {MAX_RUNS} reglas por el mismo cambio."
ALREADY_RAN = "Esta regla ya había actuado por el mismo cambio: no se repite, para no dar vueltas."
WHOLE_RULE = "Volver a actuar"

# Cuántas tareas muestra la prueba de una regla.
TRIED_TASKS = 10


# --- Qué tareas cumplen las condiciones ------------------------------------------------------


def matches(rule: Automatizacion, task: Tarea) -> bool:
    """Si la tarea cumple todas las condiciones. `matching_conditions` es su equivalente en SQL y un
    test comprueba que coinciden."""
    if rule.condicion_tipo_id not in (None, task.tipo_id):
        return False

    if rule.condicion_prioridad_id not in (None, task.prioridad_id):
        return False

    if rule.condicion_etiqueta_id is not None and rule.condicion_etiqueta_id not in {
        label.id for label in task.etiquetas
    }:
        return False

    if rule.condicion_campo_id is None:
        return True

    # Sin valor no hay fila; una casilla solo la tiene si está marcada.
    row = task.valores.get(rule.condicion_campo_id)

    return (
        row is not None
        and rule.condicion_campo.activo
        and rule.condicion_opcion_id in (None, row.valor_opcion_id)
        and rule.condicion_persona_id in (None, row.valor_usuario_id)
    )


def matching_conditions(rule: Automatizacion) -> list:
    conditions = [Tarea.proyecto_id == rule.proyecto_id]

    if rule.condicion_tipo_id is not None:
        conditions.append(Tarea.tipo_id == rule.condicion_tipo_id)

    if rule.condicion_prioridad_id is not None:
        conditions.append(Tarea.prioridad_id == rule.condicion_prioridad_id)

    if rule.condicion_etiqueta_id is not None:
        conditions.append(
            db.exists().where(
                TareaEtiqueta.tarea_id == Tarea.id,
                TareaEtiqueta.etiqueta_id == rule.condicion_etiqueta_id,
                Etiqueta.id == TareaEtiqueta.etiqueta_id,
                Etiqueta.activo,
            )
        )

    if rule.condicion_campo_id is not None:
        conditions.append(
            db.exists().where(
                ValorCampo.tarea_id == Tarea.id,
                ValorCampo.campo_id == rule.condicion_campo_id,
                CampoPersonalizado.id == ValorCampo.campo_id,
                CampoPersonalizado.activo,
                *(
                    column == value
                    for column, value in (
                        (ValorCampo.valor_opcion_id, rule.condicion_opcion_id),
                        (ValorCampo.valor_usuario_id, rule.condicion_persona_id),
                    )
                    if value is not None
                ),
            )
        )

    return conditions


def _pending_tasks(rule: Automatizacion):
    """Las que cumplen las condiciones y no están terminadas."""
    return (
        db.select(Tarea)
        .join(EstadoTareaProyecto, EstadoTareaProyecto.id == Tarea.estado_id)
        .where(
            *matching_conditions(rule),
            EstadoTareaProyecto.categoria.not_in([c.value for c in FINISHED_CATEGORIES]),
        )
    )


# --- Qué hace una regla con una tarea --------------------------------------------------------


@dataclass(frozen=True)
class Step:
    """Una acción de una regla sobre una tarea concreta."""

    todo: str
    done: str
    # Hace la acción; recibe el autor y dónde se juntan los avisos.
    run: Callable
    # Por qué no se puede o no hace falta, o None.
    blocker: str | None = None
    # No hace falta: la tarea ya está así.
    needless: bool = False
    changes_task: bool = True


def steps(rule: Automatizacion, task: Tarea, cause_id: int | None = None) -> Iterator[Step]:
    """Lo que la regla haría con la tarea, en su orden. Es un generador: al ejecutarlas, cada acción
    se decide después de hecha la anterior."""
    for name, todo in action_texts(rule).items():
        yield _STEPS[name](rule, task, todo, cause_id)


def _label_step(rule, task, todo, _cause) -> Step:
    label = rule.accion_etiqueta
    already = label.id in {each.id for each in task.etiquetas}

    def run(actor, notices):
        service.update_task(
            task,
            current_raw(task),
            actor=actor,
            assignee_ids=_assignees(task),
            expected_version=task.version,
            label_ids=[*(each.id for each in task.etiquetas), label.id],
        )

    blocker = "Ya la tiene." if already else None

    if not label.activo:
        blocker = f"La etiqueta «{label.nombre}» está archivada."

    return Step(todo, f"le puso la etiqueta «{label.nombre}»", run, blocker, already)


def _sprint_step(rule, task, todo, _cause) -> Step:
    active = rule.accion_sprint == RuleSprint.EN_CURSO
    wanted = SprintState.ACTIVO if active else SprintState.PLANIFICADO
    target = next((s for s in open_sprints(task.proyecto) if s.estado == wanted), None)
    already = False
    blocker = None

    if not task.proyecto.usa_sprints:
        blocker = "El proyecto no trabaja con sprints."
    elif target is None:
        blocker = "No hay un sprint en curso." if active else "No hay un próximo sprint planificado."
    elif task.sprint is not None and task.sprint.id == target.id:
        already, blocker = True, "Ya está en ese sprint."
    else:
        blocker = sprint_blocker(task, with_subtasks=service.has_subtasks(task))

    return Step(
        todo,
        f"la pasó a «{target.nombre}»" if target else "",
        lambda actor, notices: service.set_sprint(task, target.id, actor=actor),
        blocker,
        already,
    )


def _person_step(rule, task, todo, _cause) -> Step:
    person = rule.accion_responsable
    already = person.id in _assignees(task)
    blocker = "Ya la tiene a su cargo." if already else None

    if not already and person.id not in participant_ids(task.proyecto):
        blocker = f"{full_name(person)} ya no participa en el proyecto."

    def run(actor, notices):
        service.update_task(
            task,
            current_raw(task),
            actor=actor,
            assignee_ids=[*_assignees(task), person.id],
            expected_version=task.version,
            notify=False,
        )
        notices.assigned.setdefault((rule.id, person), (actor, []))[1].append(task)

    return Step(todo, f"la asignó a {full_name(person)}", run, blocker, already)


def _state_step(rule, task, todo, _cause) -> Step:
    state = rule.accion_estado
    already = state.id == task.estado_id
    blocker = "Ya está en ese estado." if already else service.family_blocker(task, state)

    if not state.activo:
        blocker = f"El estado «{state.nombre}» está desactivado."

    def run(actor, notices):
        service.change_state(task, state.id, actor=actor, notify=False)
        notices.moved[task] = actor

    return Step(todo, f"la pasó a «{state.nombre}»", run, blocker, already)


def _notice_step(rule, task, todo, cause_id) -> Step:
    people = rule_notice_people(task, _NOTICE_PEOPLE[rule.accion_aviso](task), cause_id)
    what = _what_happened(rule, task)

    def run(actor, notices):
        for person in people:
            notices.told.setdefault((rule.id, person), (rule.nombre, what, []))[2].append(task)

    if len(people) == 1:
        done = f"avisó a {full_name(people[0])}"
    else:
        done = f"avisó a {len(people)} personas"

    return Step(
        todo,
        done,
        run,
        None if people else "No hay nadie a quien avisar.",
        changes_task=False,
    )


_STEPS = {
    "accion_etiqueta": _label_step,
    "accion_sprint": _sprint_step,
    "accion_responsable": _person_step,
    "accion_estado": _state_step,
    "accion_aviso": _notice_step,
}

_NOTICE_PEOPLE = {
    RuleNotice.RESPONSABLES: lambda task: [
        a.usuario for a in task.responsables_vigentes if a.usuario.activo
    ],
    RuleNotice.SEGUIDORES: followers,
    RuleNotice.GESTION: lambda task: [
        m.usuario
        for m in task.proyecto.miembros_vigentes
        if m.es_responsable and m.usuario.activo
    ],
}


def _assignees(task: Tarea) -> list[int]:
    return [assignment.usuario_id for assignment in task.responsables_vigentes]


def _what_happened(rule: Automatizacion, task: Tarea) -> str:
    return {
        RuleEvent.CATEGORIA: f"pasó a «{task.estado.nombre}»",
        RuleEvent.ASIGNADA: "tiene un responsable nuevo",
        RuleEvent.VENCIDA: "venció sin terminar",
        RuleEvent.DESDE_TICKET: "se creó desde un ticket",
    }[RuleEvent(rule.evento)]


# --- Actuar ----------------------------------------------------------------------------------


class _Notices:
    """Los avisos de las reglas, que salen juntos al final: cada persona recibe uno por regla, y no
    uno por tarea."""

    def __init__(self) -> None:
        self.assigned: dict[tuple[int, User], tuple[SystemActor, list[Tarea]]] = {}
        self.moved: dict[Tarea, SystemActor] = {}
        self.told: dict[tuple[int, User], tuple[str, str, list[Tarea]]] = {}

    def send(self) -> None:
        for (_rule, person), (actor, tasks) in self.assigned.items():
            notify_tasks_assigned(tasks, actor, person)

        by_state: dict[int, list[Tarea]] = {}

        for task in self.moved:
            by_state.setdefault(task.estado_id, []).append(task)

        for tasks in by_state.values():
            notify_tasks_state(followed_by_person(tasks), self.moved[tasks[0]])

        for (_rule, person), (name, what, tasks) in self.told.items():
            notify_rule(name, what, tasks, person)


class _Batch:
    """Lo que varias cadenas de una misma operación comparten: las reglas, que se leen una vez, y los
    avisos."""

    def __init__(self) -> None:
        self.notices = _Notices()
        self.pending: list[_Chain] = []
        self._rules: dict[tuple, list[Automatizacion]] = {}

    def rules(self, project_id: int, event: RuleEvent, category: str | None):
        key = (project_id, event, category)

        if key not in self._rules:
            conditions = [Automatizacion.proyecto_id == project_id]

            if category is not None:
                conditions.append(Automatizacion.categoria == category)

            self._rules[key] = switched_on(event, *conditions)

        return self._rules[key]

    def finish(self) -> None:
        for chain in self.pending:
            chain.run()

        self.notices.send()


class _Chain:
    """Lo que un solo suceso pone en marcha en una tarea."""

    def __init__(self, batch: _Batch, task: Tarea, cause_id: int | None, only=None) -> None:
        self.batch, self.task, self.cause_id = batch, task, cause_id
        # Con una tarea vencida, las reglas a las que les falta actuar.
        self.only: set[int] | None = only
        self.events: deque[tuple[RuleEvent, str | None]] = deque()
        self.ran: set[int] = set()
        self.stopped: set[int] = set()
        self.runs = 0

    def add(self, event: RuleEvent, category: str | None = None) -> "_Chain":
        self.events.append((event, category))

        return self

    def run(self) -> None:
        while self.events:
            event, category = self.events.popleft()

            for rule in self.batch.rules(self.task.proyecto_id, event, category):
                if self._still_happens(event, category) and self._concerns(rule, event):
                    self._try(rule, event)

    def _still_happens(self, event: RuleEvent, category: str | None) -> bool:
        """Otra regla pudo cambiar la tarea mientras tanto."""
        if event == RuleEvent.VENCIDA:
            return not self.task.terminada

        return category is None or self.task.estado.categoria == category

    def _concerns(self, rule: Automatizacion, event: RuleEvent) -> bool:
        if event == RuleEvent.VENCIDA and self.only is not None and rule.id not in self.only:
            return False

        return matches(rule, self.task)

    def _try(self, rule: Automatizacion, event: RuleEvent) -> None:
        if rule.id in self.ran:
            self._stop(rule, event, ALREADY_RAN)
        elif len(self.ran) >= MAX_RUNS:
            self._stop(rule, event, LIMIT_REACHED)
        else:
            self.ran.add(rule.id)
            self._act(rule, event)

    def _stop(self, rule: Automatizacion, event: RuleEvent, reason: str) -> None:
        """Queda anotado una vez, y solo si la regla habría cambiado algo."""
        if rule.id not in self.stopped and any(
            step.blocker is None and step.changes_task for step in steps(rule, self.task)
        ):
            self.stopped.add(rule.id)
            self._record(rule, event, [], [[WHOLE_RULE, reason]])

    def _act(self, rule: Automatizacion, event: RuleEvent) -> None:
        actor = SystemActor(
            id=rule.usuario_creacion_id,
            name=f"La regla «{rule.nombre}»",
            context={"regla": rule.nombre},
            cause_id=self.cause_id,
            chain=self,
        )
        done, skipped = [], []

        for step in steps(rule, self.task, self.cause_id):
            reason = step.blocker

            if reason is None:
                try:
                    with db.session.begin_nested():
                        step.run(actor, self.batch.notices)
                except ProjectRuleError as error:
                    reason = str(error)

            if reason is None:
                done.append(step.done)
            else:
                skipped.append([step.todo, reason])

        self._record(rule, event, done, skipped)

    def _record(self, rule: Automatizacion, event: RuleEvent, done: list, skipped: list) -> None:
        run = EjecucionAutomatizacion(
            proyecto_id=rule.proyecto_id,
            automatizacion_id=rule.id,
            tarea_id=self.task.id,
            usuario_id=self.cause_id,
            fecha_vencida=self.task.fecha_fin if event == RuleEvent.VENCIDA else None,
            hecho=done,
            omitido=skipped,
        )
        db.session.add(run)
        db.session.flush()
        self.runs += 1

        if done and has_request_context():
            g.setdefault("rule_runs", []).append(run.id)


_open_batch: ContextVar[_Batch | None] = ContextVar("rules_batch", default=None)


def after_change(
    task: Tarea, event: RuleEvent, *, actor: User | SystemActor, category: str | None = None
) -> None:
    """Pone en marcha las reglas que esperan ese suceso. Lo llama quien acaba de hacer el cambio."""
    if isinstance(actor, SystemActor) and actor.chain is not None:
        # Lo hizo una regla: sigue la misma cadena.
        actor.chain.add(event, category)
        return

    batch = _open_batch.get()
    chain = _Chain(
        batch or _Batch(), task, None if isinstance(actor, SystemActor) else actor.id
    ).add(event, category)
    chain.batch.pending.append(chain)

    if batch is None:
        chain.batch.finish()


@contextmanager
def together():
    """Para cambiar varias tareas a la vez: las reglas actúan al final, cuando ya se avisó de los
    cambios de la persona, y sus avisos salen juntos."""
    batch = _Batch()
    token = _open_batch.set(batch)

    try:
        yield
    finally:
        _open_batch.reset(token)

    batch.finish()


# --- Probar sin ejecutar ---------------------------------------------------------------------


@dataclass(frozen=True)
class Trial:
    """Qué haría una regla ahora mismo. `total` son todas las tareas que cumplen sus condiciones."""

    total: int
    tasks: list[tuple[Tarea, list[Step]]]


def try_rule(rule: Automatizacion) -> Trial:
    """Solo lee: las acciones se describen con lo que cada tarea tiene ahora y ninguna se hace."""
    found = _pending_tasks(rule)

    if rule.evento == RuleEvent.CATEGORIA:
        found = found.where(EstadoTareaProyecto.categoria != rule.categoria)
    elif rule.evento == RuleEvent.VENCIDA:
        found = found.where(Tarea.fecha_fin.is_not(None))

    order = Tarea.fecha_fin if rule.evento == RuleEvent.VENCIDA else Tarea.public_id.desc()
    total = db.session.scalar(db.select(func.count()).select_from(found.subquery()))
    tasks = db.session.scalars(
        found.options(*ROW_OPTIONS).order_by(order, Tarea.id).limit(TRIED_TASKS)
    ).all()

    return Trial(total, [(task, list(steps(rule, task))) for task in tasks])


# --- Las que vencen --------------------------------------------------------------------------


def _overdue_tasks(rule: Automatizacion, today: date):
    """Las que vencieron desde que la regla está encendida y todavía no la pusieron en marcha."""
    return _pending_tasks(rule).where(
        Tarea.fecha_fin < today,
        Tarea.fecha_fin >= rule.encendida_desde,
        ~db.exists().where(
            EjecucionAutomatizacion.automatizacion_id == rule.id,
            EjecucionAutomatizacion.tarea_id == Tarea.id,
            EjecucionAutomatizacion.fecha_vencida == Tarea.fecha_fin,
        ),
    )


def projects_with_overdue(today: date) -> list[int]:
    """Los proyectos con alguna, para bloquear solo esos."""
    editable = db.select(Proyecto.id).where(editable_project_condition())
    rules = switched_on(RuleEvent.VENCIDA, Automatizacion.proyecto_id.in_(editable))

    return sorted(
        {
            rule.proyecto_id
            for rule in rules
            if db.session.scalar(db.select(_overdue_tasks(rule, today).exists()))
        }
    )


def run_overdue_rules(project: Proyecto, today: date) -> int:
    """Actúa sobre las tareas vencidas del proyecto. Devuelve cuántas veces actuó una regla."""
    lock_project(project)

    if project.solo_lectura:
        return 0

    batch = _Batch()
    due: dict[Tarea, set[int]] = {}

    for rule in batch.rules(project.id, RuleEvent.VENCIDA, None):
        for task in db.session.scalars(
            _overdue_tasks(rule, today)
            .order_by(Tarea.fecha_fin, Tarea.id)
            .execution_options(populate_existing=True)
        ):
            due.setdefault(task, set()).add(rule.id)

    batch.pending = [
        _Chain(batch, task, None, only).add(RuleEvent.VENCIDA) for task, only in due.items()
    ]
    batch.finish()

    return sum(chain.runs for chain in batch.pending)
