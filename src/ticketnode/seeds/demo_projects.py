"""Carga de los proyectos de demostración (solo desarrollo).

Usa los servicios reales, así que cada tarea, comentario y cambio pasa por las mismas reglas que en
la aplicación. La historia se cuenta **en el orden en que ocurrió**: se reúnen los hechos de un
proyecto, se ordenan por su día y se ejecutan uno a uno (una tarea madre no puede terminar antes que
las suyas). Como los servicios anotan la hora actual, cada hecho se fecha en cuanto ocurre.

Un proyecto se reconoce por su nombre: volver a ejecutarla no duplica ni toca lo que ya existe. Solo
completa lo que se pudo cargar después: los vínculos con los tickets y los equipos de demostración,
las dependencias entre las tareas, la línea base, cómo iban los proyectos, los sprints, las
versiones, los errores que escalaron los tickets, los documentos, los registros de riesgos y
decisiones, las reglas, las tareas que se repiten, las plantillas y los portafolios.
"""

from collections import defaultdict
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from functools import partial

from sqlalchemy import delete, func, update
from werkzeug.datastructures import MultiDict

from ..extensions import db
from ..formatting import local_day, start_of_local_day
from ..models import (
    Activo,
    ActualizacionEstado,
    Automatizacion,
    Comment,
    DocumentoProyecto,
    DocumentoVersion,
    EjecucionAutomatizacion,
    ErrorEscalado,
    Grupo,
    LineaBase,
    LineaBaseTarea,
    Notificacion,
    NotificationEvent,
    Prioridad,
    ProjectEvent,
    ProjectHistory,
    ProjectMethod,
    ProjectRole,
    ProjectVisibility,
    Proyecto,
    ProyectoMiembro,
    RaidType,
    RegistroRaid,
    Sprint,
    Tarea,
    TareaActivo,
    TareaDependencia,
    TareaRecurrente,
    TareaResponsable,
    TareaSprint,
    TareaTicket,
    TaskCategory,
    Ticket,
    TicketHistory,
    TipoProyecto,
    TipoTarea,
    User,
    VersionProyecto,
    ViewKind,
    VistaGuardada,
)
from ..projects.base import ProjectDataError, ProjectRuleError
from ..projects.baselines import list_baselines, save_baseline
from ..projects.documents import create_document, update_document
from ..projects.fields import active_fields, add_field
from ..projects.labels import active_labels, add_label
from ..projects.members import add_member
from ..projects.raid import close_raid, register_raid
from ..projects.releases import create_release, publish_release
from ..projects.rules import add_rule, switch_rule
from ..projects.saved_views import save_view, view_params
from ..projects.service import (
    ACTIONS,
    create_project,
    set_favorite,
    set_receives_errors,
)
from ..projects.service import change_state as change_project_state
from ..projects.sprints import (
    close_sprint,
    create_sprint,
    list_sprints,
    start_sprint,
    unfinished_tasks,
)
from ..projects.states import active_states
from ..projects.status_updates import latest_update, publish_status
from ..security import CLOSED_STATE, RESOLVED_STATE
from ..sla.periods import current_time
from ..sla.work_calendar import resolve_work_calendar
from ..tasks import service
from ..tasks.cadence import next_date
from ..tasks.comments import add_comment
from ..tasks.dependency_changes import add_dependency
from ..tasks.links import link_asset, link_ticket
from ..tasks.recurring import add_recurring, create_due, pause_recurring
from ..tasks.releases import put_in_release
from ..tasks.sprints import put_in_sprint
from ..tasks.triage import reject_report, report_error
from ..tasks.workdays import Workdays
from ..tickets.service import TicketRuleError
from ..tickets.tasks import add_task, set_done
from .demo_automation import DEMO_AUTOMATION, DemoRecurring, DemoRule
from .demo_documents import DEMO_PAPERS, DemoDocument, DemoRaid
from .demo_portfolios import seed_demo_portfolios
from .demo_projects_data import (
    DEMO_PROJECTS,
    DEMO_TICKET_TASKS,
    DONE,
    MARCELA,
    NETWORK,
    NETWORK_HISTORY,
    DemoProject,
    DemoSprint,
    DemoTask,
)
from .demo_templates import seed_demo_templates
from .demo_tickets.loader import find_demo_tickets

# La jornada en la que se reparten los hechos de un mismo día.
DAY_START = timedelta(hours=9)
DAY_LENGTH = timedelta(hours=8)

# Cuándo quedó cada fila. Todas nacen con la hora en que empezó la transacción (`now()`).
_STAMPED = (
    ActualizacionEstado.fecha_hora,
    Proyecto.fecha_creacion,
    ProyectoMiembro.fecha_inicio,
    ProjectHistory.fecha_hora,
    VistaGuardada.fecha_creacion,
    Tarea.fecha_creacion,
    TareaResponsable.fecha_asignacion,
    Comment.fecha_creacion,
    TareaTicket.fecha_vinculo,
    TareaActivo.fecha_vinculo,
    TareaDependencia.fecha_inicio,
    LineaBase.fecha_hora,
    Sprint.fecha_creacion,
    Sprint.fecha_iniciado,
    Sprint.fecha_terminado,
    TareaSprint.fecha_inicio,
    TareaSprint.fecha_fin,
    VersionProyecto.fecha_creacion,
    VersionProyecto.fecha_terminada,
    ErrorEscalado.fecha_creacion,
    ErrorEscalado.fecha_revision,
    DocumentoProyecto.fecha_creacion,
    DocumentoVersion.fecha_hora,
    RegistroRaid.fecha_creacion,
    RegistroRaid.fecha_cierre,
    Automatizacion.fecha_creacion,
    EjecucionAutomatizacion.fecha_hora,
    TareaRecurrente.fecha_creacion,
    TicketHistory.fecha_hora,
)


class DemoProjectsError(RuntimeError):
    """No se pudo cargar la demostración; el mensaje dice por qué."""


@dataclass
class DemoProjectsResult:
    created: int = 0
    skipped: int = 0
    tasks: int = 0
    ticket_tasks: int = 0
    linked: int = 0
    dependencies: int = 0
    baselines: int = 0
    updates: int = 0
    estimated: int = 0
    sprints: int = 0
    releases: int = 0
    reports: int = 0
    documents: int = 0
    register: int = 0
    rules: int = 0
    recurring: int = 0
    templates: int = 0
    portfolios: int = 0
    warnings: list[str] = field(default_factory=list)


def seed_demo_projects(now: datetime | None = None) -> DemoProjectsResult:
    """Crea los proyectos que falten, en una sola transacción. `now` lo fijan las pruebas."""
    result = DemoProjectsResult()
    now = now or current_time()

    try:
        base = _Base(_users(), _Days(local_day(now)))
        existing = set(db.session.scalars(db.select(Proyecto.nombre)))

        for item in DEMO_PROJECTS:
            if item.name in existing:
                result.skipped += 1
                continue

            result.tasks += _Story(item, base).tell()
            result.created += 1
            result.sprints += len(item.sprints)

        stored = _stored_tasks()

        if finished := _add_finished(base, stored):
            result.tasks += finished
            stored = _stored_tasks()

        result.estimated = _add_hours(stored)
        result.linked = _link(base.users, now, result, stored)
        result.dependencies = _add_dependencies(base.users, stored)
        result.baselines = _add_baselines(base.users, stored)
        result.updates = _add_updates(base.users, stored)
        result.sprints += _add_sprints(base.users, stored)
        result.releases = _add_releases(base.users, stored)
        result.reports = _add_reports(base.users, stored, now)
        result.documents, result.register = _add_papers(base, stored)
        result.rules, result.recurring = _add_automation(base, stored, now)
        result.ticket_tasks = _add_ticket_tasks(base, now)
        result.templates = seed_demo_templates(base.users[MARCELA])
        result.portfolios = seed_demo_portfolios(base.users[MARCELA])
        db.session.commit()
    except (ProjectDataError, ProjectRuleError, TicketRuleError) as error:
        db.session.rollback()
        raise DemoProjectsError(f"No se cargó ningún proyecto. {error}") from error
    except Exception:
        db.session.rollback()
        raise

    return result


# --- Lo que hace falta antes ------------------------------------------------------------------


def _users() -> dict[str, User]:
    wanted = {person for item in DEMO_PROJECTS for person in (item.lead, *item.leads, *item.members)}
    found = {
        user.username: user
        for user in db.session.scalars(db.select(User).where(User.username.in_(wanted)))
        if user.activo
    }

    if missing := sorted(wanted - set(found)):
        raise DemoProjectsError(
            f"Faltan usuarios de demostración activos ({', '.join(missing)}): "
            "ejecuta antes seed-demo."
        )

    return found


class _Days:
    """Los días hábiles alrededor de hoy, según el calendario laboral de la organización."""

    def __init__(self, today: date) -> None:
        self._clock = resolve_work_calendar().clock
        self._first = self._clock.next_workday(today)

    def __getitem__(self, offset: int) -> date:
        """0 es hoy (o el próximo día hábil), -1 el anterior y 1 el siguiente."""
        day = self._first
        move, step = self._clock.next_workday, timedelta(days=1)

        if offset < 0:
            move, step = self._clock.previous_workday, -step

        for _ in range(abs(offset)):
            day = move(day + step)

        return day

    def text(self, offset: int | None) -> str | None:
        """Como llega de un formulario."""
        return None if offset is None else self[offset].isoformat()


class _Shifted(_Days):
    """Los días de una historia que no se cuenta desde hoy: `shift` es cuánto antes empezó."""

    def __init__(self, days: _Days, shift: int) -> None:
        self._clock, self._first, self._shift = days._clock, days._first, shift

    def __getitem__(self, offset: int) -> date:
        return super().__getitem__(offset + self._shift)


class _Base:
    """Lo común a todos los proyectos."""

    def __init__(self, users: dict[str, User], days: _Days) -> None:
        self.users = users
        self.days = days
        self.project_types = _ids(TipoProyecto.codigo, TipoProyecto.id)
        self.task_types = _ids(TipoTarea.codigo, TipoTarea.id)
        self.priorities = _ids(Prioridad.codigo, Prioridad.id)
        self.groups = _ids(Grupo.nombre, Grupo.id)

        if missing := sorted({item.group for item in DEMO_PROJECTS if item.group} - set(self.groups)):
            raise DemoProjectsError(
                f"Faltan grupos de demostración ({', '.join(missing)}): ejecuta antes seed-demo."
            )


def _ids(name, row_id) -> dict[str, str]:
    """El número de cada uno por su nombre, en texto: como llega de un formulario."""
    return {key: str(value) for key, value in db.session.execute(db.select(name, row_id))}


# --- Las fechas -------------------------------------------------------------------------------


def _stamp(moment: datetime) -> None:
    """Pasa a `moment` lo que esta transacción acaba de escribir: es lo único que todavía lleva la
    hora exacta en que empezó."""
    db.session.flush()

    for column in _STAMPED:
        _write(column.class_, column == func.now(), {column.key: moment})


def _stamp_modified(rows, moment: datetime) -> None:
    """La última modificación: la escribe la aplicación, no `now()`."""
    for row in rows:
        model = type(row)
        _write(
            model,
            (model.id == row.id) & model.fecha_modificacion.is_not(None),
            {"fecha_modificacion": moment},
        )


def _write(model, condition, values: dict) -> None:
    db.session.execute(
        update(model)
        .where(condition)
        .values(values)
        .execution_options(synchronize_session=False)
    )


# --- Un proyecto con su historia --------------------------------------------------------------


@dataclass(frozen=True)
class _Fact:
    """Algo que ocurrió un día. `order` decide entre los de un mismo día, y `run` puede devolver lo
    que cambió además de su tarea."""

    day: int
    order: int
    run: Callable[[], list | None]
    task: DemoTask | None = None


class _Story:
    """Crea un proyecto y repite, en orden, lo que pasó con él."""

    def __init__(self, item: DemoProject, base: _Base) -> None:
        self.item = item
        self.base = base
        self.users = base.users
        self.lead = base.users[item.lead]
        self.project: Proyecto | None = None
        self.tasks: dict[DemoTask | int, Tarea] = {}

    def tell(self) -> int:
        """Cuántas tareas creó."""
        by_day = defaultdict(list)

        for fact in sorted(self._facts(), key=lambda fact: (fact.day, fact.order)):
            by_day[fact.day].append(fact)

        for day, facts in by_day.items():
            opening = start_of_local_day(self.base.days[day]) + DAY_START

            for number, fact in enumerate(facts):
                changed = fact.run() or []
                moment = opening + DAY_LENGTH * number / len(facts)
                _stamp(moment)
                own = self.project if fact.task is None else self.tasks[id(fact.task)]
                _stamp_modified([own, *changed], moment)

        new_ids = [task.id for task in self.tasks.values()]
        # Son avisos de una historia que ya pasó.
        db.session.execute(delete(Notificacion).where(Notificacion.tarea_id.in_(new_ids)))
        db.session.expire_all()

        return len(new_ids)

    # --- Los hechos ---

    def _facts(self) -> Iterator[_Fact]:
        item = self.item
        yield _Fact(item.created, 0, self._create_project)
        yield _Fact(item.start, 2, self._start_project)

        for task in item.tasks:
            yield from self._task_facts(task, None, item.created + 1)

        yield from _Sprints(
            item, self.lead, self.base.days.__getitem__, lambda: self.project, self._find
        ).facts()

    def _find(self, title: str) -> Tarea | None:
        return next(
            (self.tasks[id(t)] for t in _all_tasks(self.item.tasks) if t.title == title), None
        )

    def _task_facts(self, task: DemoTask, parent: DemoTask | None, created: int) -> Iterator[_Fact]:
        created = created if task.created is None else task.created
        level = 0 if parent is None else 1
        yield _Fact(created, 1, lambda: self._create_task(task, parent), task)

        for day, state in task.moves:
            # Las subtareas terminan antes que la suya, y todo lo demás ocurre antes de terminar.
            order = 9 - level if state == DONE else 3
            yield _Fact(day, order, lambda d=day, s=state: self._move(task, d, s), task)

        if task.progress is not None:
            day, percent = task.progress
            yield _Fact(day, 4, lambda: self._progress(task, percent), task)

        if task.blocked is not None:
            day, reason = task.blocked
            yield _Fact(day, 5, lambda: self._block(task, reason), task)

        for day, author, text in task.comments:
            yield _Fact(
                day, 6, lambda a=author, t=text: self._comment(task, a, t), task
            )

        for child in task.children:
            yield from self._task_facts(child, task, created)

    def _create_project(self) -> None:
        item, base = self.item, self.base
        self.project = project = create_project(
            {
                "nombre": item.name,
                "objetivo": item.goal,
                "metodologia": item.method,
                "tipo_id": base.project_types.get(item.kind),
                "prioridad_id": base.priorities.get(item.priority),
                "visibilidad": (
                    ProjectVisibility.DE_EQUIPO if item.group else ProjectVisibility.PRIVADO
                ).value,
                "grupo_id": base.groups.get(item.group),
                "fecha_inicio": base.days.text(item.start),
                "fecha_fin": base.days.text(item.end),
            },
            actor=self.lead,
            member_ids=[self.users[name].id for name in item.members],
        )

        for name in item.leads:
            add_member(
                project, self.users[name].id, ProjectRole.RESPONSABLE.value, actor=self.lead
            )

        for name, tone in item.labels:
            add_label(project, {"nombre": name, "tono": tone}, actor=self.lead)

        for name, kind, options in item.fields:
            add_field(project, name, kind, options, actor=self.lead)

        for name in item.favorite_of:
            set_favorite(project, True, user=self.users[name])

        db.session.flush()
        db.session.expire(project)
        self._read(project)

        for view in item.views:
            self._save_view(view)

    def _read(self, project: Proyecto) -> None:
        """Lo que el proyecto tiene, por su nombre."""
        self.project = project
        self.labels = {label.nombre: label.id for label in active_labels(project)}
        self.fields = {campo.nombre: campo for campo in active_fields(project)}
        self.states = {state.nombre: state.id for state in active_states(project)}

    def _save_view(self, view) -> None:
        kind = ViewKind(view.kind)
        chosen = MultiDict(
            [
                (name, self._reference(text))
                for name, texts in view.params.items()
                for text in texts
            ]
        )
        save_view(
            self.project,
            view.name,
            kind=kind,
            params=view_params(self.project, kind, chosen),
            shared=True,
            actor=self.lead,
        )

    def _reference(self, text: str) -> str:
        """«campo:Sede» es la clave de ese campo y «etiqueta:Compras», el número de esa etiqueta."""
        what, _, name = text.partition(":")

        if what == "campo":
            return self.fields[name].clave

        return str(self.labels[name]) if what == "etiqueta" else text

    def _start_project(self) -> None:
        change_project_state(self.project, ACTIONS["start"], actor=self.lead)
        db.session.flush()
        _write(
            Proyecto,
            Proyecto.id == self.project.id,
            {"fecha_inicio_real": self.base.days[self.item.start]},
        )

    def _create_task(self, item: DemoTask, parent: DemoTask | None) -> None:
        base = self.base
        task = service.create_task(
            self.project,
            {
                "titulo": item.title,
                "descripcion": item.description,
                "tipo_id": base.task_types.get(item.kind),
                "prioridad_id": base.priorities.get(item.priority),
                "fecha_inicio": base.days.text(item.start),
                "fecha_fin": base.days.text(item.end),
                "fecha_fija": item.fixed,
                "estimacion": item.hours,
            },
            actor=self.lead,
            assignee_ids=[self.users[name].id for name in item.who],
            state_id=None if item.state is None else self.states[item.state],
            parent=None if parent is None else self.tasks[id(parent)],
            label_ids=[self.labels[name] for name in item.labels],
            custom={
                self.fields[name].clave: self._field_text(self.fields[name], value)
                for name, value in item.values.items()
            },
            notify=False,
        )
        self.tasks[id(item)] = task

        for text, done in item.steps:
            step = service.add_step(task, text, actor=self.lead)

            if done:
                service.set_step(task, step.id, True, actor=self._worker(item))

    def _field_text(self, campo, value: str | int) -> str:
        """El texto que llegaría del formulario para ese campo."""
        if campo.tipo == "FECHA":
            return self.base.days.text(value)

        if campo.tipo == "PERSONA":
            return str(self.users[value].id)

        if campo.tipo == "LISTA":
            return next(str(option.id) for option in campo.opciones_vigentes if option.nombre == value)

        return value

    def _worker(self, item: DemoTask) -> User:
        """Quien mueve la tarea: su primer responsable o, si no tiene, quien lleva el proyecto."""
        return self.users[item.who[0]] if item.who else self.lead

    def _move(self, item: DemoTask, day: int, state: str) -> None:
        task = self.tasks[id(item)]
        first = task.fecha_inicio_real is None
        service.change_state(task, self.states[state], actor=self._worker(item), notify=False)
        db.session.flush()
        real = {}

        if first and task.fecha_inicio_real is not None:
            real["fecha_inicio_real"] = self.base.days[day]

        if task.fecha_fin_real is not None:
            real["fecha_fin_real"] = self.base.days[day]

        if real:
            _write(Tarea, Tarea.id == task.id, real)

    def _progress(self, item: DemoTask, percent: int) -> None:
        service.set_progress(self.tasks[id(item)], percent, actor=self._worker(item))

    def _block(self, item: DemoTask, reason: str) -> None:
        service.block_task(self.tasks[id(item)], reason, actor=self._worker(item))

    def _comment(self, item: DemoTask, author: str, text: str) -> None:
        add_comment(self.tasks[id(item)], text, actor=self.users[author])


# --- Los tickets y los equipos ----------------------------------------------------------------


def _all_tasks(tasks: tuple[DemoTask, ...]) -> Iterator[DemoTask]:
    for task in tasks:
        yield task
        yield from _all_tasks(task.children)


def _stored_tasks() -> dict[tuple[str, str], Tarea]:
    """Las tareas de los proyectos de demostración, por su proyecto y su título."""
    return {
        (task.proyecto.nombre, task.titulo): task
        for task in db.session.scalars(
            db.select(Tarea)
            .join(Tarea.proyecto)
            .where(Proyecto.nombre.in_([item.name for item in DEMO_PROJECTS]))
        )
    }


def _add_hours(stored: dict[tuple[str, str], Tarea]) -> int:
    """Estima en horas las tareas que se cargaron antes de que la demostración lo hiciera; devuelve
    cuántas. Una estimación que alguien cambió o quitó se respeta, y un proyecto terminado no se toca."""
    touched = set(
        db.session.scalars(
            db.select(ProjectHistory.tarea_id).where(
                ProjectHistory.tipo_evento == ProjectEvent.TAREA_MODIFICADA.value,
                ProjectHistory.valor_nuevo.has_key("estimacion"),
            )
        )
    )
    added = 0

    for item in DEMO_PROJECTS:
        # Las de un proyecto Scrum van en puntos y llegan con sus sprints.
        if item.method == ProjectMethod.SCRUM:
            continue

        for demo_task in _all_tasks(item.tasks):
            task = stored.get((item.name, demo_task.title))

            if (
                demo_task.hours is not None
                and task is not None
                and not task.proyecto.solo_lectura
                and task.estimacion is None
                and task.id not in touched
            ):
                _write(Tarea, Tarea.id == task.id, {"estimacion": Decimal(demo_task.hours)})
                added += 1

    if added:
        db.session.expire_all()

    return added


def _add_dependencies(users: dict[str, User], stored: dict[tuple[str, str], Tarea]) -> int:
    """Une las tareas; devuelve cuántas dependencias nuevas hizo. Una que alguien quitó no vuelve."""
    existing = _pairs(TareaDependencia.sucesora_id, TareaDependencia.predecesora_id)
    added = 0

    for item in DEMO_PROJECTS:
        for demo_task in _all_tasks(item.tasks):
            task = stored.get((item.name, demo_task.title))

            for title, kind, days in demo_task.waits:
                other = stored.get((item.name, title))

                # Alguien pudo renombrar la tarea, o terminar o archivar el proyecto.
                if task is None or other is None or task.proyecto.solo_lectura:
                    continue

                if (task.id, other.id) in existing:
                    continue

                try:
                    add_dependency(task, other, kind, str(days), actor=users[item.lead])
                except ProjectRuleError:
                    # O cancelarla, o unirla de otra forma: la demostración no lo discute.
                    continue

                _stamp(max(task.fecha_creacion, other.fecha_creacion))
                added += 1

    return added


class _Finished(_Story):
    """Agrega lo que el equipo de redes ya terminó a un proyecto que estaba cargado de antes."""

    def __init__(self, base: _Base, project: Proyecto) -> None:
        super().__init__(NETWORK, base)
        # Los días se cuentan desde el inicio del proyecto: pudo cargarse hace semanas.
        days = _Days(project.fecha_inicio)
        self.base = _Base(base.users, _Shifted(days, -NETWORK.start))
        self._read(project)

    def _facts(self) -> Iterator[_Fact]:
        for task in NETWORK_HISTORY:
            yield from self._task_facts(task, None, NETWORK.created + 1)


def _add_finished(base: _Base, stored: dict[tuple[str, str], Tarea]) -> int:
    """Devuelve cuántas tareas agregó: ninguna si el proyecto ya tiene alguna de ellas."""
    project = next((t.proyecto for (name, _title), t in stored.items() if name == NETWORK.name), None)

    if project is None or project.solo_lectura or project.fecha_inicio is None:
        return 0

    if project.fecha_inicio > base.days[NETWORK.start]:
        # Alguien atrasó su inicio: esto quedaría terminado en el futuro.
        return 0

    if any((NETWORK.name, task.title) in stored for task in NETWORK_HISTORY):
        return 0

    try:
        with db.session.begin_nested():
            return _Finished(base, project).tell()
    except (KeyError, ProjectDataError, ProjectRuleError):
        # Alguien cambió los estados, las etiquetas o las personas del proyecto.
        return 0


def _add_baselines(users: dict[str, User], stored: dict[tuple[str, str], Tarea]) -> int:
    """Guarda la línea base de los proyectos que no tienen ninguna; devuelve cuántas."""
    added = 0

    for item in DEMO_PROJECTS:
        project = next((t.proyecto for (name, _title), t in stored.items() if name == item.name), None)

        if item.baseline is None or project is None or project.solo_lectura:
            continue

        # Los días se cuentan desde el inicio del proyecto: pudo cargarse hace semanas.
        if project.fecha_inicio is None or list_baselines(project):
            continue

        try:
            baseline = save_baseline(project, item.baseline.note, actor=users[item.lead])
        except ProjectRuleError:
            # Alguien le quitó las fechas a todo.
            continue

        days = _Days(project.fecha_inicio)

        for title, planned in item.baseline.planned.items():
            if task := stored.get((item.name, title)):
                start, end = (None if day is None else days[day - item.start] for day in planned)
                _write(
                    LineaBaseTarea,
                    db.and_(
                        LineaBaseTarea.linea_base_id == baseline.id,
                        LineaBaseTarea.tarea_id == task.id,
                    ),
                    {"fecha_inicio": start, "fecha_fin": end},
                )

        _stamp(start_of_local_day(days[item.baseline.day - item.start]) + DAY_START)
        added += 1

    return added


def _add_updates(users: dict[str, User], stored: dict[tuple[str, str], Tarea]) -> int:
    """Cuenta cómo iban los proyectos en los que nadie lo ha hecho; devuelve cuántas veces."""
    added = 0

    for item in DEMO_PROJECTS:
        project = next((t.proyecto for (name, _title), t in stored.items() if name == item.name), None)

        if not item.updates or project is None or project.solo_lectura or latest_update(project):
            continue

        if project.fecha_inicio is None:
            continue

        # Desde el inicio del proyecto, como la línea base.
        days = _Days(project.fecha_inicio)

        for told in item.updates:
            day = days[told.day - item.start]
            entry = publish_status(project, told.health, told.text, actor=users[item.lead])
            _write(
                ActualizacionEstado,
                ActualizacionEstado.id == entry.id,
                {"salud_calculada": told.by_dates, "avance": told.percent},
            )
            _stamp(start_of_local_day(day) + DAY_START)
            # La semana corre desde que se contó, no desde que se cargó.
            _write(Proyecto, Proyecto.id == project.id, {"seguimiento_desde": day})
            added += 1

    if added:
        db.session.expire_all()

    return added


def _add_sprints(users: dict[str, User], stored: dict[tuple[str, str], Tarea]) -> int:
    """Crea los sprints de los proyectos que no tienen ninguno; devuelve cuántos."""
    added = 0

    for item in DEMO_PROJECTS:
        project = next((t.proyecto for (name, _title), t in stored.items() if name == item.name), None)

        if not item.sprints or project is None or project.solo_lectura or not project.usa_sprints:
            continue

        # Como en la línea base, los días se cuentan desde el inicio del proyecto.
        if project.fecha_inicio is None or list_sprints(project):
            continue

        tasks = {title: task for (name, title), task in stored.items() if name == item.name}

        try:
            with db.session.begin_nested():
                _tell_sprints(item, project, tasks, users[item.lead])
        except ProjectRuleError:
            # Alguien terminó o cambió tanto las tareas que esta historia ya no se puede contar.
            continue

        added += len(item.sprints)

    return added


class _Sprints:
    """Los sprints de un proyecto como hechos de su historia: crearlos, iniciarlos y cerrarlos.

    `day` da la fecha de un día de la historia y `find`, la tarea con ese título, si existe. Cada
    hecho devuelve lo que cambió, para fecharlo."""

    def __init__(
        self,
        item: DemoProject,
        lead: User,
        day: Callable[[int], date],
        project: Callable[[], Proyecto],
        find: Callable[[str], Tarea | None],
    ) -> None:
        self.item = item
        self.lead = lead
        self.day = day
        self.project = project
        self.find = find
        self.created: list[Sprint] = []

    def facts(self) -> Iterator[_Fact]:
        """Primero se crea con sus tareas, después se cierra el anterior y al empezar se inicia."""
        for number, demo in enumerate(self.item.sprints):
            yield _Fact(demo.created, 10, partial(self._create, demo))

            if demo.start > 0:
                continue

            if number:
                yield _Fact(demo.created, 11, partial(self._close, number - 1))

            yield _Fact(demo.start, 2, partial(self._start, number))

            for day, title in demo.late:
                yield _Fact(day, 4, partial(self._put, number, [title]))

    def _create(self, demo: DemoSprint) -> list:
        sprint = create_sprint(
            self.project(),
            {
                "nombre": f"Sprint {len(self.created) + 1}",
                "objetivo": demo.goal,
                "fecha_inicio": self.day(demo.start).isoformat(),
                "fecha_fin": self.day(demo.end).isoformat(),
                "capacidad": demo.capacity,
            },
            actor=self.lead,
        )
        self.created.append(sprint)

        return self._put(len(self.created) - 1, demo.tasks)

    def _put(self, number: int, titles) -> list:
        tasks = [task for title in titles if (task := self.find(title)) is not None]
        put_in_sprint(tasks, self.created[number], actor=self.lead)

        return []

    def _close(self, number: int) -> list:
        sprint = self.created[number]
        pending = unfinished_tasks(sprint)
        close_sprint(sprint, self.created[number + 1].id, actor=self.lead)

        return [sprint, *pending]

    def _start(self, number: int) -> list:
        sprint = self.created[number]
        start_sprint(sprint, actor=self.lead, today=self.day(self.item.sprints[number].start))

        return [sprint]


def _add_releases(users: dict[str, User], stored: dict[tuple[str, str], Tarea]) -> int:
    """Crea las versiones de los proyectos que no tienen ninguna; devuelve cuántas."""
    added = 0

    for item in DEMO_PROJECTS:
        project = next((t.proyecto for (name, _title), t in stored.items() if name == item.name), None)

        if not item.releases or project is None or project.solo_lectura or not project.usa_versiones:
            continue

        if project.fecha_inicio is None or db.session.scalar(
            db.select(db.exists().where(VersionProyecto.proyecto_id == project.id))
        ):
            continue

        tasks = {title: task for (name, title), task in stored.items() if name == item.name}

        try:
            with db.session.begin_nested():
                _tell_releases(item, project, tasks, users[item.lead])
        except ProjectRuleError:
            # Alguien reabrió o quitó lo que salía en ellas.
            continue

        added += len(item.releases)

    return added


def _tell_releases(
    item: DemoProject, project: Proyecto, tasks: dict[str, Tarea], lead: User
) -> None:
    """Crea, llena y publica las versiones, cada cosa en su día."""
    days = _Days(project.fecha_inicio)
    modified = {task.id: task.fecha_modificacion for task in tasks.values()}

    def moment(day: int, hour: int) -> datetime:
        return start_of_local_day(days[day - item.start]) + timedelta(hours=hour)

    for demo in item.releases:
        release = create_release(
            project,
            {
                "nombre": demo.name,
                "descripcion": demo.about,
                "fecha_prevista": days.text(demo.planned - item.start),
            },
            actor=lead,
        )
        _stamp(moment(demo.created, 10))
        put_in_release([tasks[t] for t in demo.tasks if t in tasks], release, actor=lead)

        if demo.published is None:
            _stamp(moment(demo.created, 11))
            continue

        # Lo que ya salió se fue agregando al terminarlo: basta con el día en que se publicó.
        _stamp(moment(demo.published, 16))
        publish_release(release, 0, actor=lead)
        _stamp(moment(demo.published, 17))
        _stamp_modified([release], moment(demo.published, 17))

    # Agruparlas en versiones no cuenta como un cambio reciente de sus tareas.
    for task_id, before in modified.items():
        _write(Tarea, Tarea.id == task_id, {"fecha_modificacion": before})

    if item.reports:
        set_receives_errors(project, True, actor=lead)

    _forget_notices(NotificationEvent.VERSION_PUBLICADA)
    db.session.expire_all()


def _add_reports(
    users: dict[str, User], stored: dict[tuple[str, str], Tarea], now: datetime
) -> int:
    """Los errores que los tickets escalaron, con los ya revisados primero; devuelve cuántos. Solo
    queda el aviso de los que esperan."""
    existing = _pairs(ErrorEscalado.proyecto_id, ErrorEscalado.ticket_id)
    added = 0

    for item in DEMO_PROJECTS:
        project = next((t.proyecto for (name, _title), t in stored.items() if name == item.name), None)

        if project is None or project.solo_lectura or not project.recibe_errores:
            continue

        tickets = find_demo_tickets([report.ticket for report in item.reports])

        for demo in item.reports:
            ticket = tickets.get(demo.ticket)

            if (
                ticket is None
                or (project.id, ticket.id) in existing
                or ticket.estado.codigo == CLOSED_STATE
            ):
                continue

            reported = min(ticket.fecha_creacion + timedelta(hours=2), now)
            report = report_error(
                ticket,
                project.id,
                {"titulo": demo.title, "descripcion": demo.description},
                actor=users[demo.who],
            )
            _stamp(reported)

            if demo.rejected:
                reject_report(report, demo.rejected, actor=users[item.lead])
                _stamp(min(reported + timedelta(days=1), now))
                _forget_notices(NotificationEvent.ERROR_RECIBIDO, NotificationEvent.ERROR_REVISADO)

            added += 1

    return added


def _add_papers(base: _Base, stored: dict[tuple[str, str], Tarea]) -> tuple[int, int]:
    """Los documentos y el registro de los proyectos que no tienen; devuelve cuántos de cada uno."""
    documents = register = 0

    for item in DEMO_PROJECTS:
        papers = DEMO_PAPERS.get(item.name)
        project = next((t.proyecto for (name, _title), t in stored.items() if name == item.name), None)

        if papers is None or project is None or project.solo_lectura or project.fecha_inicio is None:
            continue

        # Desde el inicio del proyecto, como la línea base.
        days = _Days(project.fecha_inicio)

        def moment(day: int, hour: int, days=days, item=item) -> datetime:
            return start_of_local_day(days[day - item.start]) + timedelta(hours=hour)

        if not _has_any(DocumentoProyecto, project):
            for demo in papers.documents:
                _tell_document(demo, project, base.users, moment)
                documents += 1

        if not _has_any(RegistroRaid, project):
            for demo in papers.register:
                _tell_raid(demo, project, base, moment)
                register += 1

    _forget_notices(NotificationEvent.RAID_ASIGNADO)
    db.session.expire_all()

    return documents, register


def _has_any(model, project: Proyecto) -> bool:
    return db.session.scalar(db.select(db.exists().where(model.proyecto_id == project.id)))


def _tell_document(demo: DemoDocument, project: Proyecto, users: dict[str, User], moment) -> None:
    content = demo.content
    document = create_document(
        project,
        {"tipo": demo.kind, "titulo": demo.title, "contenido": content},
        actor=users[demo.who],
    )
    _stamp(moment(demo.day, 12))

    for day, who, before, after in demo.edits:
        content = content.replace(before, after)
        update_document(
            document,
            {"tipo": demo.kind, "titulo": demo.title, "contenido": content},
            actor=users[who],
            expected_version=document.version,
        )
        _stamp(moment(day, 15))
        _stamp_modified([document], moment(day, 15))


def _tell_raid(demo: DemoRaid, project: Proyecto, base: _Base, moment) -> None:
    owner = base.users[demo.owner].id if demo.owner else None

    # Quien salió del proyecto ya no puede tener nada a su cargo.
    if owner not in {member.usuario_id for member in project.miembros_vigentes}:
        owner = None

    # Una decisión que ya se había tomado se registra así, sin nada que cerrar después.
    taken = demo.kind == RaidType.DECISION and demo.closed is not None
    item = register_raid(
        project,
        demo.kind,
        {
            "titulo": demo.title,
            "detalle": demo.detail,
            "respuesta": demo.answer,
            "probabilidad": str(demo.odds) if demo.odds else None,
            "impacto": str(demo.impact) if demo.impact else None,
            "responsable_id": str(owner) if owner else None,
            "tomada": taken,
        },
        actor=base.users[demo.who],
    )

    # La regla pide hoy o después; aquí «hoy» es el día de la carga, que puede ser otro.
    if demo.review is not None:
        item.fecha_revision = base.days[demo.review]
        db.session.flush()

    _stamp(moment(demo.day, 11))

    if demo.closed and not taken:
        day, who, state, result = demo.closed
        close_raid(
            item, state, result, actor=base.users[who], expected_version=item.version
        )
        _stamp(moment(day, 16))
        _stamp_modified([item], moment(day, 16))


def _add_automation(
    base: _Base, stored: dict[tuple[str, str], Tarea], now: datetime
) -> tuple[int, int]:
    """Las reglas y las tareas que se repiten de los proyectos que no tienen; devuelve cuántas."""
    rules = recurring = 0

    for item in DEMO_PROJECTS:
        demos = DEMO_AUTOMATION.get(item.name)
        project = next((t.proyecto for (name, _title), t in stored.items() if name == item.name), None)

        if demos is None or project is None or project.solo_lectura:
            continue

        if not _has_any(Automatizacion, project):
            for demo in demos.rules:
                _tell_rule(demo, project, base)
                rules += 1

        if not _has_any(TareaRecurrente, project):
            for demo in demos.recurring:
                _tell_recurring(demo, project, base, now)
                recurring += 1

    db.session.expire_all()

    return rules, recurring


def _tell_rule(demo: DemoRule, project: Proyecto, base: _Base) -> None:
    labels = {label.nombre: str(label.id) for label in active_labels(project)}
    # Cada dato de la regla, con lo que dice cómo se llama lo que nombra.
    ids = {
        "condicion_etiqueta": labels,
        "accion_etiqueta": labels,
        "condicion_tipo": base.task_types,
        "condicion_prioridad": base.priorities,
        "accion_responsable": {name: str(user.id) for name, user in base.users.items()},
    }
    chosen = {
        name: ids[name][value] if name in ids else value
        for name, value in (demo.only | demo.then).items()
    }
    rule = add_rule(
        project, {"nombre": demo.name, "evento": demo.when, **chosen}, actor=base.users[demo.who]
    )

    if demo.since is not None:
        switch_rule(rule, True, actor=base.users[demo.who])
        rule.encendida_desde = base.days[demo.since]

    moment = start_of_local_day(base.days[demo.day]) + timedelta(hours=10)
    _stamp(moment)
    _stamp_modified([rule], moment)


def _tell_recurring(demo: DemoRecurring, project: Proyecto, base: _Base, now: datetime) -> None:
    owner = base.users[demo.who]
    start = base.days[demo.day]
    members = {member.usuario_id for member in project.miembros_vigentes}
    people = [base.users[name] for name in demo.to if base.users[name].id in members]
    labels = [label.id for label in active_labels(project) if label.nombre in demo.labels]
    item = add_recurring(
        project,
        {
            "titulo": demo.title,
            "descripcion": demo.text,
            "prioridad_id": base.priorities.get(demo.priority),
            "plazo": str(demo.days),
            "fecha_inicio": start.isoformat(),
            **demo.cadence,
        },
        actor=owner,
        assignee_ids=[user.id for user in people],
        label_ids=labels,
    )
    _stamp(start_of_local_day(start) + timedelta(hours=8))

    if demo.paused:
        pause_recurring(item, True, actor=owner)
        paused = start_of_local_day(base.days[demo.day + 1]) + timedelta(hours=9)
        _stamp(paused)
        _stamp_modified([item], paused)

        return

    # Las que habría creado el planificador, en su día.
    workdays = Workdays()
    item.proxima_fecha = next_date(item, start - timedelta(days=1))
    created: list[Tarea] = []

    while (moment := _creation(item, workdays)) is not None and moment <= now:
        if created:
            _finish(created[-1], people, created[-1].fecha_fin)

        created.append(create_due(item.id, local_day(moment)))
        _stamp(moment)

    # La última queda por hacer, salvo que su plazo ya haya pasado.
    if created and created[-1].fecha_fin < local_day(now):
        _finish(created[-1], people, created[-1].fecha_fin)

    db.session.execute(
        delete(Notificacion).where(Notificacion.tarea_id.in_([task.id for task in created]))
    )


def _creation(item: TareaRecurrente, workdays: Workdays) -> datetime | None:
    if item.proxima_fecha is None:
        return None

    return start_of_local_day(workdays.starting(item.proxima_fecha)) + timedelta(hours=8)


def _finish(task: Tarea, people: list[User], day: date) -> None:
    """La hace quien la tiene, el día en que terminaba su plazo."""
    done = next(s for s in active_states(task.proyecto) if s.categoria == TaskCategory.HECHA)
    service.change_state(task, done.id, actor=people[0], notify=False)
    db.session.flush()
    _write(Tarea, Tarea.id == task.id, {"fecha_inicio_real": day, "fecha_fin_real": day})
    moment = start_of_local_day(day) + timedelta(hours=15)
    _stamp(moment)
    _stamp_modified([task], moment)
    db.session.expire(task)


def _forget_notices(*events: NotificationEvent) -> None:
    """Borra los avisos que esta transacción acaba de crear: son de una historia que ya pasó."""
    db.session.flush()
    db.session.execute(
        delete(Notificacion).where(
            Notificacion.tipo_evento.in_([event.value for event in events]),
            Notificacion.fecha_creacion == func.now(),
        )
    )


def _tell_sprints(
    item: DemoProject, project: Proyecto, tasks: dict[str, Tarea], lead: User
) -> None:
    """Agrega los sprints a un proyecto que ya estaba cargado, en el orden en que pasó."""
    days = _Days(project.fecha_inicio)
    modified = {task.id: task.fecha_modificacion for task in tasks.values()}

    # Una demostración cargada antes de los sprints tenía las estimaciones en horas.
    for demo_task in _all_tasks(item.tasks):
        if demo_task.hours is not None and demo_task.title in tasks:
            tasks[demo_task.title].estimacion = Decimal(demo_task.hours)

    sprints = _Sprints(item, lead, lambda day: days[day - item.start], lambda: project, tasks.get)

    for fact in sorted(sprints.facts(), key=lambda fact: (fact.day, fact.order)):
        moment = start_of_local_day(sprints.day(fact.day)) + timedelta(hours=7 + fact.order)
        changed = fact.run()
        _stamp(moment)
        _stamp_modified([row for row in changed if isinstance(row, Sprint)], moment)

    # Ninguna entró antes de existir.
    created = db.select(Tarea.fecha_creacion).where(Tarea.id == TareaSprint.tarea_id)
    _write(
        TareaSprint,
        TareaSprint.proyecto_id == project.id,
        {"fecha_inicio": func.greatest(TareaSprint.fecha_inicio, created.scalar_subquery())},
    )

    # Planificar lo que ya pasó no cuenta como un cambio reciente de sus tareas.
    for task_id, before in modified.items():
        _write(Tarea, Tarea.id == task_id, {"fecha_modificacion": before})

    db.session.expire_all()


def _link(
    users: dict[str, User],
    now: datetime,
    result: DemoProjectsResult,
    stored: dict[tuple[str, str], Tarea],
) -> int:
    """Vincula cada tarea con sus tickets y equipos; devuelve cuántos vínculos nuevos hizo. Uno que
    alguien quitó no vuelve."""
    wanted = [(item, task) for item in DEMO_PROJECTS for task in _all_tasks(item.tasks)]
    tickets = find_demo_tickets([key for _, task in wanted for key in task.tickets])
    codes = [code for _, task in wanted for code in task.assets]
    assets = {
        asset.codigo: asset
        for asset in db.session.scalars(
            db.select(Activo).where(Activo.codigo.in_(codes), Activo.activo.is_(True))
        )
    }
    with_ticket = _pairs(TareaTicket.tarea_id, TareaTicket.ticket_id)
    with_asset = _pairs(TareaActivo.tarea_id, TareaActivo.activo_id)
    linked = 0

    if not tickets:
        result.warnings.append(
            "No están los tickets de demostración: las tareas quedan sin sus vínculos con ellos. "
            "Los carga seed-demo-tickets."
        )

    if not assets:
        result.warnings.append(
            "No están los equipos de demostración: las tareas quedan sin sus vínculos con ellos. "
            "Los carga seed-demo-assets."
        )

    for item, demo_task in wanted:
        task = stored.get((item.name, demo_task.title))

        # Alguien pudo renombrar la tarea, o terminar o archivar el proyecto.
        if task is None or task.proyecto.solo_lectura:
            continue

        actor, created = users[item.lead], task.fecha_creacion

        for ticket in filter(None, map(tickets.get, demo_task.tickets)):
            if (task.id, ticket.id) not in with_ticket:
                opened = ticket.fecha_creacion + timedelta(hours=1)
                link_ticket(task, ticket, actor=actor)
                _stamp(min(max(created, opened), now))
                linked += 1

        for asset in filter(None, map(assets.get, demo_task.assets)):
            if (task.id, asset.id) not in with_asset:
                link_asset(task, asset.id, actor=actor)
                _stamp(created)
                linked += 1

    return linked


def _pairs(*columns) -> set[tuple[int, int]]:
    return {tuple(row) for row in db.session.execute(db.select(*columns))}


def _add_ticket_tasks(base: _Base, now: datetime) -> int:
    """Las tareas internas de algunos tickets que siguen en curso."""
    tickets = find_demo_tickets([item.ticket for item in DEMO_TICKET_TASKS])
    existing = _pairs(Tarea.ticket_id, Tarea.titulo)
    new_ids = []

    for item in DEMO_TICKET_TASKS:
        ticket: Ticket | None = tickets.get(item.ticket)

        if (
            ticket is None
            or (ticket.id, item.title) in existing
            or ticket.estado.codigo in (RESOLVED_STATE, CLOSED_STATE)
        ):
            continue

        worker = base.users[item.who]
        opened = ticket.fecha_creacion
        task = add_task(
            ticket,
            {"titulo": item.title, "fecha_fin": base.days.text(item.due)},
            assignee_id=worker.id,
            actor=worker,
        )
        _stamp(min(opened + timedelta(hours=3), now))

        if item.done:
            finished = min(opened + timedelta(days=1), now)
            set_done(ticket, task.public_id, True, actor=worker)
            _stamp(finished)
            _write(
                Tarea,
                Tarea.id == task.id,
                {"fecha_fin_real": local_day(finished), "fecha_modificacion": finished},
            )

        new_ids.append(task.id)

    db.session.execute(delete(Notificacion).where(Notificacion.tarea_id.in_(new_ids)))
    db.session.expire_all()

    return len(new_ids)
