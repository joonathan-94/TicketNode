"""Los errores que los tickets le escalan a un proyecto y su revisión (docs/06, RN-219 y RN-220).

El personal escala desde un ticket a un proyecto que lo permite, aunque no participe en él. El
error espera ahí, fuera del backlog y de las métricas, hasta que alguien del proyecto lo acepta (y
nace su tarea), lo une a una tarea que ya existía o lo rechaza con un motivo.

**Orden de los bloqueos:** primero el ticket y después el proyecto. Quién puede hacer cada cosa lo
comprueban las rutas. Nada hace commit.
"""

from sqlalchemy import func
from sqlalchemy.orm import joinedload

from ..cleaning import clean_required_reason
from ..extensions import db
from ..models import (
    ErrorEscalado,
    ProjectEvent,
    Proyecto,
    ReportState,
    Tarea,
    TareaTicket,
    Ticket,
    TicketEvent,
    TipoTarea,
    User,
)
from ..notifications.events import notify_error_reported, notify_error_reviewed
from ..projects.base import ProjectRuleError
from ..projects.history import record_event
from ..projects.queries import editable_project_condition, receives_errors_condition
from ..security import CLOSED_STATE
from ..tickets.service import record_ticket_event
from ..tickets.versioning import lock_ticket
from . import service
from .links import create_task_for_ticket, link_ticket
from .validation import clean_text_fields

E = ProjectEvent

ERROR_CODE = "ERROR"
# Cuántos de los ya revisados se muestran.
REVIEWED_SHOWN = 20


# --- Leer ------------------------------------------------------------------------------------


def receiving_projects() -> list[Proyecto]:
    """A cuáles se puede escalar. Su nombre lo ve todo el personal: así lo aceptó quien gestiona
    cada uno."""
    return list(
        db.session.scalars(
            db.select(Proyecto)
            .where(receives_errors_condition(), editable_project_condition())
            .order_by(func.lower(Proyecto.nombre))
        )
    )


def _reports(*conditions):
    return (
        db.select(ErrorEscalado)
        .where(*conditions)
        .options(
            joinedload(ErrorEscalado.ticket).joinedload(Ticket.estado),
            joinedload(ErrorEscalado.escalado_por),
            joinedload(ErrorEscalado.revisado_por),
            joinedload(ErrorEscalado.tarea),
        )
    )


def pending_reports(project: Proyecto) -> list[ErrorEscalado]:
    """Los que esperan, el más antiguo primero."""
    return list(
        db.session.scalars(
            _reports(
                ErrorEscalado.proyecto_id == project.id,
                ErrorEscalado.estado == ReportState.PENDIENTE,
            ).order_by(ErrorEscalado.id)
        )
    )


def reviewed_reports(project: Proyecto) -> list[ErrorEscalado]:
    """Los últimos que se revisaron."""
    return list(
        db.session.scalars(
            _reports(
                ErrorEscalado.proyecto_id == project.id,
                ErrorEscalado.estado != ReportState.PENDIENTE,
            )
            .order_by(ErrorEscalado.fecha_revision.desc(), ErrorEscalado.id.desc())
            .limit(REVIEWED_SHOWN)
        )
    )


def get_report(project: Proyecto, report_id: int) -> ErrorEscalado | None:
    return db.session.scalar(
        _reports(ErrorEscalado.proyecto_id == project.id, ErrorEscalado.id == report_id)
    )


def reports_of_ticket(ticket: Ticket) -> list[ErrorEscalado]:
    """Los que esperan o se rechazaron. Uno aceptado ya se ve como tarea vinculada."""
    return list(
        db.session.scalars(
            _reports(
                ErrorEscalado.ticket_id == ticket.id,
                ErrorEscalado.estado != ReportState.ACEPTADO,
            )
            .options(joinedload(ErrorEscalado.proyecto))
            .order_by(ErrorEscalado.id.desc())
        )
    )


def released_fix(ticket: Ticket) -> str | None:
    """El código de una tarea vinculada que ya salió publicada, si no queda ninguna otra por
    terminar o por publicar: conviene mirar si el ticket se puede resolver."""
    tasks = db.session.scalars(
        db.select(Tarea)
        .join(TareaTicket, TareaTicket.tarea_id == Tarea.id)
        .where(TareaTicket.ticket_id == ticket.id, TareaTicket.fecha_desvinculo.is_(None))
        .options(joinedload(Tarea.estado), joinedload(Tarea.version_proyecto))
        .order_by(Tarea.id)
    ).all()

    if any(
        not task.terminada or (task.version_proyecto is not None and task.version_proyecto.planificada)
        for task in tasks
    ):
        return None

    return next(
        (t.codigo for t in tasks if t.version_proyecto is not None and t.version_proyecto.publicada),
        None,
    )


# --- Escalar ---------------------------------------------------------------------------------


def report_error(ticket: Ticket, project_id: int | None, raw: dict, *, actor: User) -> ErrorEscalado:
    """Escala un error al proyecto. No crea ninguna tarea: eso lo decide el proyecto."""
    values = clean_text_fields(raw)
    lock_ticket(ticket)

    if ticket.estado.codigo == CLOSED_STATE:
        raise ProjectRuleError("El ticket está cerrado: primero hay que reabrirlo.")

    project = next((p for p in receiving_projects() if p.id == project_id), None)

    if project is None:
        raise ProjectRuleError("Ese proyecto no recibe errores: elige otro.")

    service.open_project(project)

    # Pudo cambiar mientras se esperaba el bloqueo.
    if not (project.recibe_errores and project.usa_versiones):
        raise ProjectRuleError("Ese proyecto no recibe errores: elige otro.")

    if _is_waiting(project, ticket):
        raise ProjectRuleError(
            f"El ticket ya tiene un error por revisar en «{project.nombre}»: espera su respuesta."
        )

    report = ErrorEscalado(
        **values, proyecto_id=project.id, ticket_id=ticket.id, escalado_por_usuario_id=actor.id
    )
    db.session.add(report)
    db.session.flush()
    _record(E.ERROR_RECIBIDO, report, actor)
    _record_in_ticket(TicketEvent.ERROR_ESCALADO, report, actor)
    notify_error_reported(report, actor)

    return report


def _is_waiting(project: Proyecto, ticket: Ticket) -> bool:
    return db.session.scalar(
        db.select(
            db.exists().where(
                ErrorEscalado.proyecto_id == project.id,
                ErrorEscalado.ticket_id == ticket.id,
                ErrorEscalado.estado == ReportState.PENDIENTE,
            )
        )
    )


# --- Revisar ---------------------------------------------------------------------------------


def accept_report(report: ErrorEscalado, sprint_id: int | None, *, actor: User) -> Tarea:
    """Crea la tarea, vinculada al ticket y con su prioridad, en `sprint_id` o, con None, en el
    backlog (en un proyecto Kanban, en su primer estado)."""
    _open(report)
    kind = db.session.scalar(
        db.select(TipoTarea).where(TipoTarea.codigo == ERROR_CODE, TipoTarea.activo.is_(True))
    )
    level = report.ticket.prioridad
    task = create_task_for_ticket(
        report.proyecto,
        {
            "titulo": report.titulo,
            "descripcion": report.descripcion,
            "tipo_id": "" if kind is None else str(kind.id),
            "prioridad_id": str(level.id) if level is not None and level.activo else "",
        },
        report.ticket,
        actor=actor,
    )

    if sprint_id is not None:
        service.set_sprint(task, sprint_id, actor=actor)

    _accepted(report, task, actor)

    return task


def join_report(report: ErrorEscalado, task: Tarea | None, *, actor: User) -> None:
    """Lo une a una tarea del proyecto que ya trataba ese error."""
    _open(report)

    if task is None or task.proyecto_id != report.proyecto_id:
        raise ProjectRuleError("Esa tarea no existe en este proyecto.")

    linked = db.session.scalar(
        db.select(
            db.exists().where(
                TareaTicket.tarea_id == task.id,
                TareaTicket.ticket_id == report.ticket_id,
                TareaTicket.fecha_desvinculo.is_(None),
            )
        )
    )

    if not linked:
        link_ticket(task, report.ticket, actor=actor)

    _accepted(report, task, actor)


def reject_report(report: ErrorEscalado, reason: str | None, *, actor: User) -> None:
    reason = clean_required_reason(reason, ProjectRuleError, "Escribe el motivo.")
    _open(report)
    _review(report, ReportState.RECHAZADO, actor, reason=reason)
    _record(E.ERROR_RECHAZADO, report, actor, reason=reason)
    _record_in_ticket(TicketEvent.ERROR_RECHAZADO, report, actor)
    notify_error_reviewed(report, actor)


def _open(report: ErrorEscalado) -> None:
    lock_ticket(report.ticket)
    service.open_project(report.proyecto)
    db.session.refresh(report)

    if not report.pendiente:
        raise ProjectRuleError(f"Ese error ya fue {report.estado_nombre.lower()}.")


def _accepted(report: ErrorEscalado, task: Tarea, actor: User) -> None:
    _review(report, ReportState.ACEPTADO, actor, task=task)
    _record(E.ERROR_ACEPTADO, report, actor, task=task)
    notify_error_reviewed(report, actor)


def _review(
    report: ErrorEscalado,
    state: ReportState,
    actor: User,
    *,
    task: Tarea | None = None,
    reason: str | None = None,
) -> None:
    # Se leen antes de cambiar nada: leer puede enviar a la base una fila a medio cambiar.
    reviewer_id, task_id = actor.id, None if task is None else task.id
    report.revisado_por_usuario_id = reviewer_id
    report.tarea_id = task_id
    report.estado = state.value
    report.motivo_rechazo = reason
    report.fecha_revision = func.now()
    db.session.flush()
    db.session.expire(report, ["tarea", "revisado_por"])


def _record(
    event: ProjectEvent,
    report: ErrorEscalado,
    actor: User,
    *,
    task: Tarea | None = None,
    reason: str | None = None,
) -> None:
    record_event(
        event,
        project=report.proyecto,
        task=task,
        actor=actor,
        new={
            "error": report.titulo,
            "ticket": f"#{report.ticket.public_id} {report.ticket.titulo}",
        },
        context={"motivo": reason} if reason else None,
    )


def _record_in_ticket(event: TicketEvent, report: ErrorEscalado, actor: User) -> None:
    record_ticket_event(
        report.ticket,
        event,
        actor=actor,
        new_value={"proyecto": report.proyecto.nombre},
        context={"error_id": report.id},
    )
