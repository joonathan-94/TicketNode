"""El backlog de un proyecto Scrum: el orden de sus tareas y la página que lo muestra junto a los
sprints (docs/06, RN-210).

**El orden** es uno para todo el proyecto (`tareas.orden_backlog`): vale igual dentro de un sprint
que en el backlog. Entre una tarea y la siguiente queda un hueco de `BACKLOG_STEP`, así que mover una
escribe solo su fila; cuando un hueco se agota, se numera de nuevo el proyecto. Cambiar el orden no
sube la versión de la tarea ni queda en el historial: no cambia la tarea, y nadie quiere leer cada
vez que alguien ordenó.
"""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date

from sqlalchemy import func, or_, text
from sqlalchemy.orm import joinedload, selectinload

from ..extensions import db
from ..models import EstadoTareaProyecto, Proyecto, Sprint, Tarea, TareaSprint, User
from ..models.tarea import FINISHED_CATEGORIES
from ..projects.base import ProjectRuleError
from ..projects.sprints import SprintLoad, list_sprints, sprint_loads
from ..security import can_edit_task
from .changes import Change, change_field
from .queries import ROW_OPTIONS
from .service import BACKLOG_STEP
from .views import TaskFilters, is_card, project_tasks, task_conditions

# El backlog muestra las primeras y ofrece ver todas, como la Lista.
BACKLOG_SHOWN = 200

_FINISHED = [category.value for category in FINISHED_CATEGORIES]


# --- Mover -----------------------------------------------------------------------------------


def move_task(
    task: Tarea,
    *,
    sprint_id: int | None,
    before: int | None = None,
    after: int | None = None,
    actor: User,
) -> Change:
    """Pone la tarea en `sprint_id` (None es el backlog), justo antes de la número `before` o
    después de la `after`; sin ninguna de las dos, conserva su orden. `Change` dice cómo
    deshacer el cambio de sprint: el orden se deshace volviendo a mover."""
    change = change_field(task, "sprint", {"valor": sprint_id}, actor=actor, version=None)

    if before is not None or after is not None:
        _place(task, before=before, after=after)

    return change


def _place(task: Tarea, *, before: int | None, after: int | None) -> None:
    number = before if before is not None else after

    if number == task.public_id:
        return

    place = _room(task, number, before=before is not None)

    if place is None:
        _renumber(task.proyecto_id)
        place = _room(task, number, before=before is not None)

    task.orden_backlog = place
    db.session.flush()


def _room(task: Tarea, number: int, *, before: bool) -> int | None:
    """El número que deja a `task` justo antes o justo después de esa otra, o None si entre las
    dos vecinas no queda ninguno."""
    others = db.select(Tarea).where(Tarea.proyecto_id == task.proyecto_id, Tarea.id != task.id)
    other = db.session.scalar(others.where(Tarea.public_id == number))

    if other is None or other.orden_backlog is None:
        raise ProjectRuleError("El backlog cambió mientras tanto: vuelve a intentarlo.")

    order = Tarea.orden_backlog
    nearest = db.session.scalar(
        db.select(func.max(order) if before else func.min(order)).where(
            Tarea.proyecto_id == task.proyecto_id,
            Tarea.id != task.id,
            order < other.orden_backlog if before else order > other.orden_backlog,
        )
    )
    step = -BACKLOG_STEP if before else BACKLOG_STEP
    limit = other.orden_backlog + 2 * step if nearest is None else nearest
    place = (other.orden_backlog + limit) // 2

    return None if place in (other.orden_backlog, limit) else place


def _renumber(project_id: int) -> None:
    db.session.flush()
    db.session.execute(
        text(
            "UPDATE tareas SET orden_backlog = en_orden.lugar * :step FROM ("
            "SELECT id, row_number() OVER (ORDER BY orden_backlog NULLS LAST, id) AS lugar "
            "FROM tareas WHERE proyecto_id = :project) AS en_orden WHERE en_orden.id = tareas.id"
        ),
        {"step": BACKLOG_STEP, "project": project_id},
    )

    for item in list(db.session.identity_map.values()):
        if isinstance(item, Tarea):
            db.session.expire(item, ["orden_backlog"])


# --- La página -------------------------------------------------------------------------------


@dataclass(frozen=True)
class BacklogRow:
    task: Tarea
    can_edit: bool
    # Si se puede cambiar de sprint: una terminada se queda en el suyo.
    can_plan: bool
    # Las vecinas a la vista: subirla es ponerla antes de una; bajarla, después de la otra.
    above: int | None = None
    below: int | None = None


@dataclass(frozen=True)
class Section:
    """Un sprint abierto con sus tareas o, sin `sprint`, el backlog."""

    sprint: Sprint | None
    rows: list[BacklogRow]
    load: SprintLoad
    # Cuántas hay con los filtros puestos; en el backlog, `rows` puede traer solo las primeras.
    total: int

    @property
    def excess(self):
        return None if self.sprint is None else self.load.excess(self.sprint)


@dataclass(frozen=True)
class Backlog:
    sprints: list[Section]
    backlog: Section
    closed: list[Sprint]

    @property
    def active(self) -> Sprint | None:
        return next((s.sprint for s in self.sprints if s.sprint.activo), None)

    @property
    def shown(self) -> int:
        return sum(len(section.rows) for section in (*self.sprints, self.backlog))


def load_backlog(
    project: Proyecto,
    filters: TaskFilters,
    *,
    user: User,
    today: date,
    editable: bool,
    show_all: bool,
) -> Backlog:
    sprints = list_sprints(project)
    open_ones = [sprint for sprint in sprints if sprint.abierto]
    loads = sprint_loads(open_ones)
    conditions = [is_card(), *task_conditions(filters, today)]
    current = TareaSprint.tarea_id == Tarea.id, TareaSprint.fecha_fin.is_(None)

    planned: dict[int, list[Tarea]] = defaultdict(list)

    for task, sprint_id in db.session.execute(
        _rows(project, Tarea, TareaSprint.sprint_id)
        .join(TareaSprint, db.and_(*current))
        .where(TareaSprint.sprint_id.in_([sprint.id for sprint in open_ones]), *conditions)
    ):
        planned[sprint_id].append(task)

    waiting = [
        EstadoTareaProyecto.categoria.not_in(_FINISHED),
        ~db.exists().where(*current).correlate(Tarea),
    ]
    statement = _rows(project, Tarea).where(*waiting, *conditions)
    # Una más de las que se muestran: dice si hay otras y es la vecina de abajo de la última.
    found = db.session.scalars(
        statement if show_all else statement.limit(BACKLOG_SHOWN + 1)
    ).all()
    backlog = found if show_all else found[:BACKLOG_SHOWN]
    following = found[len(backlog)].public_id if len(found) > len(backlog) else None
    total = (
        len(found)
        if following is None
        else db.session.scalar(
            project_tasks(project, func.count(Tarea.id)).where(*waiting, *conditions)
        )
    )

    def rows(tasks, following=None) -> list[BacklogRow]:
        numbers = [None, *(task.public_id for task in tasks), following]

        return [
            BacklogRow(
                task,
                can_edit := editable and can_edit_task(user, task),
                can_edit and not task.terminada,
                numbers[index],
                numbers[index + 2],
            )
            for index, task in enumerate(tasks)
        ]

    return Backlog(
        [
            Section(sprint, rows(planned[sprint.id]), loads[sprint.id], len(planned[sprint.id]))
            for sprint in open_ones
        ],
        Section(None, rows(backlog, following), SprintLoad(tasks=total), total),
        [sprint for sprint in sprints if not sprint.abierto],
    )


def _rows(project: Proyecto, *columns):
    return (
        project_tasks(project, *columns)
        .options(*ROW_OPTIONS, joinedload(Tarea.padre), selectinload(Tarea.etiquetas))
        .order_by(Tarea.orden_backlog.asc().nulls_last(), Tarea.id)
    )


def sprint_tasks(sprint: Sprint) -> tuple[list[Tarea], list[Tarea]]:
    """Las tareas del sprint y, si ya se cerró, las que quedaron sin terminar en él."""

    def tasks(condition):
        return list(
            db.session.scalars(
                _rows(sprint.proyecto, Tarea).where(
                    db.exists()
                    .where(
                        TareaSprint.tarea_id == Tarea.id,
                        TareaSprint.sprint_id == sprint.id,
                        condition,
                    )
                    .correlate(Tarea)
                )
            )
        )

    kept = TareaSprint.fecha_fin.is_(None)

    if sprint.fecha_terminado is not None:
        # Una que se reabrió después sí se hizo en él.
        kept = or_(
            kept, db.and_(~TareaSprint.pendiente, TareaSprint.fecha_fin > sprint.fecha_terminado)
        )

    return tasks(kept), tasks(TareaSprint.pendiente)
