"""Sacar de los días no laborales las tareas que quedaron en ellos cuando cambió el calendario
(docs/06, RN-207).

Ninguna fecha se mueve sola: el proyecto avisa (`days_off`) y quien lo gestiona las reprograma con
la misma vista previa que cualquier otro cambio (`scheduling.py`). Nada hace commit.
"""

from collections.abc import Iterable
from dataclasses import dataclass

from ..extensions import db
from ..models import Proyecto, Tarea, User
from . import service
from .progress import TaskNode, project_progress
from .queries import ROW_OPTIONS
from .schedule import off_workdays
from .scheduling import Applied, ShiftsToConfirm, apply_plan, build_plan, load_schedule
from .workdays import Workdays

CAUSE_TEXT = "un cambio del calendario laboral"
SHOWN = 4


@dataclass(frozen=True)
class DaysOff:
    """El aviso de un proyecto."""

    count: int
    # Las primeras, por su número.
    tasks: list[Tarea]
    # Si alguna puede moverse con la programación. Si no, hay que cambiarlas a mano.
    can_move: bool


def days_off(
    project: Proyecto, nodes: Iterable[TaskNode], workdays: Workdays
) -> DaysOff | None:
    """None si no hay nada que avisar. Un proyecto que no se puede cambiar no avisa."""
    if project.solo_lectura:
        return None

    found = off_workdays(nodes, workdays)

    if not found:
        return None

    tasks = db.session.scalars(
        db.select(Tarea)
        .where(Tarea.id.in_([node.id for node in found]))
        .order_by(Tarea.public_id)
        .limit(SHOWN)
    ).all()

    return DaysOff(len(found), list(tasks), any(node.moves_alone for node in found))


def reschedule(project: Proyecto, *, actor: User, confirmed: str | None) -> Applied:
    """Las lleva al siguiente día laboral, con lo que eso desplaza. Siempre pide confirmar."""
    service.open_project(project)
    workdays = Workdays()
    progress = project_progress(project, workdays)
    schedule = load_schedule(project, workdays, progress)
    moves = schedule.moves_to_workdays()

    if not moves.spans:
        return Applied(None)

    plan = build_plan(
        project,
        moves,
        schedule,
        workdays,
        actor,
        own=None,
        end_before=schedule.end(),
        warnings=_told_held(
            [n.id for n in off_workdays(progress.nodes, workdays) if not n.moves_alone]
        ),
    )
    seen = confirmed == plan.token

    if not (seen and plan.allowed):
        raise ShiftsToConfirm(plan, changed=bool(confirmed) and not seen)

    # Cualquiera de las que se mueven sirve para recordar el cambio y deshacerlo.
    return Applied(plan.shifts[0].task, *apply_plan(plan, actor, CAUSE_TEXT))


def _told_held(task_ids: list[int]) -> list[str]:
    if not task_ids:
        return []

    tasks = db.session.scalars(
        db.select(Tarea)
        .where(Tarea.id.in_(task_ids))
        .options(*ROW_OPTIONS)
        .order_by(Tarea.public_id)
    )

    return [
        f"{task.codigo} {task.titulo} queda en un día no laboral: "
        + ("tiene fecha fija" if task.fecha_fija else "ya está en curso")
        + " y no se mueve sola."
        for task in tasks
    ]
