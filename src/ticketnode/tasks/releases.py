"""En qué versión sale cada tarea (docs/06, RN-217).

Lo usan `service.py`, al cambiar la versión de una tarea o reabrirla, y `projects/releases.py`, al
publicar o descartar una versión. Quien llama ya bloqueó el proyecto. Nada hace commit.
"""

from collections.abc import Sequence

from ..extensions import db
from ..models import ProjectEvent, Tarea, User, VersionProyecto
from ..projects.history import record_event


def put_in_release(
    tasks: Sequence[Tarea], release: VersionProyecto | None, *, actor: User
) -> None:
    """Pone cada tarea en `release`; None la deja sin versión."""
    names = {task.id: _name(task.version_proyecto) for task in tasks}

    for task in tasks:
        task.version_proyecto_id = None if release is None else release.id
        record_event(
            ProjectEvent.TAREA_VERSION_CAMBIADA,
            project=task.proyecto,
            task=task,
            actor=actor,
            old={"version": names[task.id]},
            new={"version": _name(release)},
        )

    db.session.flush()

    for task in tasks:
        db.session.expire(task, ["version_proyecto"])


def _name(release: VersionProyecto | None) -> str | None:
    return None if release is None else release.nombre


def is_published(task: Tarea) -> bool:
    return task.version_proyecto is not None and not task.version_proyecto.planificada


def release_blocker(task: Tarea) -> str | None:
    """Por qué no se le puede cambiar la versión, o None si se puede."""
    if not task.proyecto.usa_versiones:
        return "Solo los proyectos Scrum y Kanban publican versiones."

    if is_published(task):
        return f"La tarea ya salió en la versión {task.version_proyecto.nombre}."

    return None
