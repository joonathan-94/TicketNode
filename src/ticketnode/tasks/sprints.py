"""El paso de las tareas por los sprints (docs/06, RN-212).

Lo usan `service.py`, al mover una tarea, y `projects/sprints.py`, al cerrar o descartar un sprint.
Quien llama ya bloqueó el proyecto y comprobó que se puede. Nada hace commit.
"""

from collections.abc import Sequence

from sqlalchemy import update

from ..database import closing_time
from ..extensions import db
from ..models import ProjectEvent, Sprint, Tarea, TareaSprint, User
from ..projects.history import record_event

BACKLOG = "Backlog"


def put_in_sprint(
    tasks: Sequence[Tarea], sprint: Sprint | None, *, actor: User, pending: bool = False
) -> None:
    """Saca cada tarea de su sprint, si está en uno, y la pone en `sprint`; None es el backlog.
    `pending`: salen porque su sprint se cerró sin terminarlas."""
    before = {task.id: BACKLOG if task.sprint is None else task.sprint.nombre for task in tasks}
    db.session.execute(
        update(TareaSprint)
        .where(TareaSprint.tarea_id.in_(before), TareaSprint.fecha_fin.is_(None))
        .values(
            fecha_fin=closing_time(TareaSprint.fecha_inicio),
            quitada_por_usuario_id=actor.id,
            pendiente=pending,
        )
        .execution_options(synchronize_session=False)
    )

    for task in tasks:
        if sprint is not None:
            db.session.add(
                TareaSprint(
                    proyecto_id=task.proyecto_id,
                    sprint_id=sprint.id,
                    tarea_id=task.id,
                    agregada_por_usuario_id=actor.id,
                )
            )

        record_event(
            ProjectEvent.TAREA_SPRINT_CAMBIADO,
            project=task.proyecto,
            task=task,
            actor=actor,
            old={"sprint": before[task.id]},
            new={"sprint": BACKLOG if sprint is None else sprint.nombre},
        )

    db.session.flush()

    for task in tasks:
        db.session.expire(task, ["sprint"])


def sprint_blocker(task: Tarea, *, with_subtasks: bool) -> str | None:
    """Por qué la tarea no se puede poner en un sprint ni quitar del suyo, o None si se puede."""
    if not task.proyecto.usa_sprints:
        return "Solo los proyectos Scrum se organizan en sprints."

    if with_subtasks:
        return "La tarea tiene subtareas: en un sprint van ellas."

    if task.terminada:
        return "La tarea ya está terminada: para moverla a otro sprint, primero reábrela."

    return None
