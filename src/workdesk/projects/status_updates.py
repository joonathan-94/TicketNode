"""Contar cómo va un proyecto y recordarlo cada semana (EVO-29; docs/06, RN-234 y RN-236).

Lo publica quien gestiona el proyecto y lo lee quien lo ve. Una actualización no se cambia ni se
borra: si algo cambió, se publica otra. Nada hace commit.
"""

from collections.abc import Iterable
from datetime import date, timedelta

from sqlalchemy import update
from sqlalchemy.orm import joinedload, selectinload

from ..cleaning import normalize_newlines
from ..extensions import db
from ..formatting import local_day
from ..models import (
    ActualizacionEstado,
    ProjectEvent,
    ProjectHealth,
    ProjectState,
    ProjectVisibility,
    Proyecto,
    ProyectoMiembro,
    User,
)
from ..models.actualizacion_estado import HEALTH_LABELS, MAX_STATUS_TEXT_LENGTH
from ..sla.periods import current_time
from ..tasks.progress import project_progress
from ..tasks.workdays import Workdays
from .base import ProjectDataError, lock_editable
from .health import project_health
from .history import record_event

PAGE_SIZE = 20
# Cada cuánto se espera una actualización de un proyecto de equipo en curso.
WEEK = timedelta(days=7)


def publish_status(project: Proyecto, health: str | None, text: str | None, *, actor: User):
    """Publica cómo va el proyecto. No sube su versión: no cambia nada que otra persona pueda
    estar editando."""
    text = normalize_newlines(text or "")
    problems = {}

    if health not in HEALTH_LABELS:
        problems["salud"] = "Elige cómo va el proyecto."

    if not text:
        problems["texto"] = "Cuenta en una o dos frases cómo va."
    elif len(text) > MAX_STATUS_TEXT_LENGTH:
        problems["texto"] = f"Máximo {MAX_STATUS_TEXT_LENGTH} caracteres."

    if problems:
        raise ProjectDataError(problems)

    lock_editable(project)
    today = local_day(current_time())
    workdays = Workdays()
    progress = project_progress(project, workdays)
    entry = ActualizacionEstado(
        proyecto_id=project.id,
        salud=ProjectHealth(health).value,
        texto=text,
        salud_calculada=project_health(project, progress, today, workdays).level,
        avance=progress.percent,
        usuario_id=actor.id,
    )
    db.session.add(entry)
    project.seguimiento_desde = today
    record_event(
        ProjectEvent.ESTADO_PUBLICADO,
        project=project,
        actor=actor,
        new={"salud": entry.nivel.label},
    )
    db.session.flush()

    return entry


def status_updates(project: Proyecto, page: int):
    """La más nueva primero."""
    return db.paginate(
        db.select(ActualizacionEstado)
        .where(ActualizacionEstado.proyecto_id == project.id)
        .options(joinedload(ActualizacionEstado.usuario))
        .order_by(ActualizacionEstado.id.desc()),
        page=page,
        per_page=PAGE_SIZE,
        max_per_page=PAGE_SIZE,
        error_out=False,
    )


def latest_updates(projects: Iterable[Proyecto]) -> dict[int, ActualizacionEstado]:
    """La última de cada proyecto, por el id del proyecto."""
    latest = (
        db.select(db.func.max(ActualizacionEstado.id))
        .where(ActualizacionEstado.proyecto_id.in_([project.id for project in projects]))
        .group_by(ActualizacionEstado.proyecto_id)
    )

    return {
        entry.proyecto_id: entry
        for entry in db.session.scalars(
            db.select(ActualizacionEstado)
            .where(ActualizacionEstado.id.in_(latest))
            .options(joinedload(ActualizacionEstado.usuario))
        )
    }


def latest_update(project: Proyecto) -> ActualizacionEstado | None:
    return latest_updates([project]).get(project.id)


# --- El recordatorio semanal -----------------------------------------------------------------


def claim_status_pending(today: date) -> list[Proyecto]:
    """Los proyectos de equipo en curso que llevan una semana sin contar cómo van. Los marca, así
    que cada uno vuelve a salir una semana después, no en la pasada siguiente. Los días no
    laborales no se le recuerda a nadie."""
    if not Workdays().works(today):
        return []

    projects = list(
        db.session.scalars(
            db.select(Proyecto)
            .where(
                Proyecto.estado == ProjectState.EN_CURSO.value,
                Proyecto.visibilidad == ProjectVisibility.DE_EQUIPO.value,
                Proyecto.fecha_archivado.is_(None),
                Proyecto.seguimiento_desde <= today - WEEK,
            )
            .options(
                selectinload(Proyecto.miembros_vigentes)
                .joinedload(ProyectoMiembro.usuario)
                .joinedload(User.rol)
            )
            .order_by(Proyecto.id)
            # Uno que alguien está cambiando lo recoge la siguiente pasada. Si acaba de publicarse,
            # PostgreSQL vuelve a comprobar la fila ya bloqueada y no sale.
            .with_for_update(skip_locked=True, key_share=True, of=Proyecto)
            .execution_options(populate_existing=True)
        )
    )

    # No es un cambio del proyecto: ni la versión ni «Modificado» se tocan.
    if projects:
        db.session.execute(
            update(Proyecto)
            .where(Proyecto.id.in_([project.id for project in projects]))
            .values(seguimiento_desde=today)
            .execution_options(synchronize_session=False)
        )

    return projects
