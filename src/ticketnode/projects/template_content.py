"""Lo que guarda una plantilla de proyecto (EVO-28; docs/06, RN-209).

Los estados, las etiquetas, los campos y las tareas con sus dependencias. **Nunca** personas, fechas,
avance, comentarios, archivos ni vínculos: aquí no hay dónde ponerlos. Los días de cada tarea son
**días laborales contados desde el inicio**: 0 es el primero, sea la fecha que sea.

Se guarda como JSON (`PlantillaProyecto.estructura`). Todo lo que se lee de ahí pasa por `parse`,
que comprueba lo que la base de datos no puede.
"""

from collections import defaultdict
from dataclasses import asdict, dataclass, field
from graphlib import CycleError, TopologicalSorter

from sqlalchemy.orm import joinedload, selectinload

from ..extensions import db
from ..formatting import format_number
from ..models import (
    DependencyType,
    FieldType,
    ProjectMethod,
    Proyecto,
    Tarea,
    TareaDependencia,
    TaskCategory,
)
from ..models.tarea import MAX_TASK_LEVEL
from ..models.tone import Tone
from ..tasks.dependencies import is_current
from ..tasks.workdays import ONE_DAY, Workdays
from .base import ProjectRuleError
from .fields import active_fields
from .labels import active_labels
from .states import DEFAULT_STATES, REQUIRED_CATEGORIES, active_states

MAX_TEMPLATE_TASKS = 500
# De sobra para el proyecto más largo que admiten las fechas de las tareas (un siglo).
MAX_TEMPLATE_DAYS = 30_000


class BrokenTemplateError(ProjectRuleError):
    """Lo guardado no se puede usar."""


@dataclass(frozen=True)
class TemplateState:
    nombre: str
    categoria: str
    tono: str
    limite_en_curso: int | None = None


@dataclass(frozen=True)
class TemplateLabel:
    nombre: str
    tono: str


@dataclass(frozen=True)
class TemplateField:
    nombre: str
    tipo: str
    opciones: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class TemplateTask:
    titulo: str
    descripcion: str | None = None
    tipo_id: int | None = None
    prioridad_id: int | None = None
    # Como se escribe: «2,5».
    estimacion: str | None = None
    # La posición de cada una en `Content.etiquetas`.
    etiquetas: list[int] = field(default_factory=list)
    pasos: list[str] = field(default_factory=list)
    # La posición de la tarea que la contiene, siempre anterior.
    dentro_de: int | None = None
    # Su primer y su último día. Sin ninguno, la tarea no tiene fechas o las toma de las suyas.
    inicio: int | None = None
    fin: int | None = None


@dataclass(frozen=True)
class TemplateLink:
    """La tarea `despues` espera a `antes`."""

    antes: int
    despues: int
    tipo: str
    dias_espera: int = 0


@dataclass(frozen=True)
class Content:
    estados: list[TemplateState]
    etiquetas: list[TemplateLabel] = field(default_factory=list)
    campos: list[TemplateField] = field(default_factory=list)
    tareas: list[TemplateTask] = field(default_factory=list)
    dependencias: list[TemplateLink] = field(default_factory=list)

    @property
    def days(self) -> int:
        """Cuántos días laborales dura; 0 si ninguna tarea tiene fechas."""
        return max((day + 1 for t in self.tareas for day in (t.inicio, t.fin) if day is not None), default=0)

    def levels(self) -> list[int]:
        """El nivel de cada tarea, desde 1."""
        found: list[int] = []

        for task in self.tareas:
            found.append(1 if task.dentro_de is None else found[task.dentro_de] + 1)

        return found

    def spans(self) -> list[tuple[int, int] | None]:
        """El primer y el último día de cada tarea; en una con subtareas, los de ellas."""
        found = [
            None
            if task.inicio is None and task.fin is None
            else (
                task.fin if task.inicio is None else task.inicio,
                task.inicio if task.fin is None else task.fin,
            )
            for task in self.tareas
        ]

        # De la última a la primera: una tarea va siempre después de la que la contiene.
        for index in range(len(self.tareas) - 1, -1, -1):
            parent, span = self.tareas[index].dentro_de, found[index]

            if parent is not None and span is not None:
                own = found[parent] or span
                found[parent] = (min(own[0], span[0]), max(own[1], span[1]))

        return found

    def dump(self) -> dict:
        return asdict(self)


def default_content(method: str) -> Content:
    """Los estados de partida de esa forma de trabajo y nada más."""
    return Content([TemplateState(*state) for state in DEFAULT_STATES[ProjectMethod(method)]])


# --- Leer lo guardado ------------------------------------------------------------------------


def parse(stored: dict) -> Content:
    """El contenido guardado, o `BrokenTemplateError` si no se puede usar."""
    try:
        content = Content(
            [TemplateState(**item) for item in stored["estados"]],
            [TemplateLabel(**item) for item in stored["etiquetas"]],
            [TemplateField(**item) for item in stored["campos"]],
            [TemplateTask(**item) for item in stored["tareas"]],
            [TemplateLink(**item) for item in stored["dependencias"]],
        )
        _check(content)
    except (KeyError, TypeError, ValueError, CycleError) as error:
        raise BrokenTemplateError(
            "El contenido de esta plantilla está dañado y no se puede usar."
        ) from error

    return content


def _check(content: Content) -> None:
    """Lo que tiene que cumplirse para poder crear un proyecto; lanza `ValueError`."""
    tasks = content.tareas
    parents = {task.dentro_de for task in tasks} - {None}

    for state in content.estados:
        TaskCategory(state.categoria), Tone(state.tono)

    for label in content.etiquetas:
        Tone(label.tono)

    for each in content.campos:
        FieldType(each.tipo)

    _need(set(REQUIRED_CATEGORIES) <= {state.categoria for state in content.estados})
    _need(len(tasks) <= MAX_TEMPLATE_TASKS)

    for index, task in enumerate(tasks):
        _need(task.dentro_de is None or 0 <= task.dentro_de < index)
        _need(all(0 <= label < len(content.etiquetas) for label in task.etiquetas))
        _need(all(0 <= day < MAX_TEMPLATE_DAYS for day in (task.inicio, task.fin) if day is not None))
        _need(task.inicio is None or task.fin is None or task.inicio <= task.fin)

    _need(max(content.levels(), default=1) <= MAX_TASK_LEVEL)
    waiting: dict[int, set[int]] = defaultdict(set)

    for link in content.dependencias:
        DependencyType(link.tipo)
        # Una tarea con subtareas no espera ni la esperan.
        _need(all(0 <= end < len(tasks) and end not in parents for end in (link.antes, link.despues)))
        _need(link.antes not in waiting[link.despues])
        waiting[link.despues].add(link.antes)

    TopologicalSorter(waiting).prepare()


def _need(condition: bool) -> None:
    if not condition:
        raise ValueError("La plantilla no cumple una de sus condiciones.")


# --- Leerlo de un proyecto -------------------------------------------------------------------


def content_of_project(project: Proyecto, workdays: Workdays | None = None) -> Content:
    """Lo que ese proyecto tiene hoy, sin lo cancelado. Quien llama ya lo bloqueó."""
    workdays = workdays or Workdays()
    tasks = _kept_tasks(project)
    labels = active_labels(project)

    if len(tasks) > MAX_TEMPLATE_TASKS:
        raise ProjectRuleError(
            f"Una plantilla admite hasta {MAX_TEMPLATE_TASKS} tareas y este proyecto tiene "
            f"{len(tasks)}."
        )

    task_index = {task.id: index for index, task in enumerate(tasks)}
    label_index = {label.id: index for index, label in enumerate(labels)}
    days = _days(project, tasks, workdays)

    return Content(
        estados=[
            TemplateState(s.nombre, s.categoria, s.tono, s.limite_en_curso)
            for s in active_states(project)
        ],
        etiquetas=[TemplateLabel(label.nombre, label.tono) for label in labels],
        campos=[
            TemplateField(f.nombre, f.tipo, [option.nombre for option in f.opciones_vigentes])
            for f in active_fields(project)
        ],
        tareas=[
            TemplateTask(
                titulo=task.titulo,
                descripcion=task.descripcion,
                tipo_id=task.tipo_id,
                prioridad_id=task.prioridad_id,
                estimacion=None if task.estimacion is None else format_number(task.estimacion),
                etiquetas=[label_index[label.id] for label in task.etiquetas],
                pasos=[step.texto for step in task.pasos],
                dentro_de=task_index.get(task.tarea_padre_id),
                inicio=days[task.id][0],
                fin=days[task.id][1],
            )
            for task in tasks
        ],
        dependencias=[
            TemplateLink(task_index[item.predecesora_id], task_index[item.sucesora_id], item.tipo, item.dias_espera)
            for item in db.session.scalars(
                db.select(TareaDependencia)
                .where(TareaDependencia.proyecto_id == project.id, is_current())
                .order_by(TareaDependencia.id)
            )
            if {item.predecesora_id, item.sucesora_id} <= task_index.keys()
        ],
    )


def _kept_tasks(project: Proyecto) -> list[Tarea]:
    """Las tareas como se leen en la Lista, cada una después de la que la contiene. Una cancelada
    no se guarda, ni lo que tiene dentro."""
    inside: dict[int | None, list[Tarea]] = defaultdict(list)

    for task in db.session.scalars(
        db.select(Tarea)
        .where(Tarea.proyecto_id == project.id)
        .options(
            joinedload(Tarea.estado), selectinload(Tarea.etiquetas), selectinload(Tarea.pasos)
        )
        .order_by(Tarea.posicion, Tarea.id)
    ):
        if task.estado.categoria != TaskCategory.CANCELADA:
            inside[task.tarea_padre_id].append(task)

    found: list[Tarea] = []

    def add(parent_id: int | None) -> None:
        for task in inside[parent_id]:
            found.append(task)
            add(task.id)

    add(None)

    return found


def _days(project: Proyecto, tasks: list[Tarea], workdays: Workdays) -> dict[int, tuple]:
    """El primer y el último día laboral de cada tarea, contados desde el inicio del proyecto (o
    desde la primera tarea, si empezó antes)."""
    known = [day for task in tasks for day in (task.fecha_inicio, task.fecha_fin) if day]
    with_dates = {t.tarea_padre_id for t in tasks if t.fecha_inicio or t.fecha_fin}

    if known and project.fecha_inicio is not None:
        known.append(project.fecha_inicio)

    first = min(known, default=None)
    found = {}

    for task in tasks:
        start = end = None

        # Las de una tarea con subtareas se calculan otra vez con las de ellas.
        if task.id not in with_dates:
            if task.fecha_inicio is not None:
                start = workdays.between(first, task.fecha_inicio)

            if task.fecha_fin is not None:
                # Una que cabe entera en un fin de semana pasa a durar un día.
                end = max(workdays.between(first, task.fecha_fin + ONE_DAY) - 1, start or 0)

        found[task.id] = (start, end)

    return found
