"""Los errores que los tickets le escalaron a un proyecto (docs/06, RN-219 y RN-220).

Los ve quien ve el proyecto y los revisa quien puede crear tareas en él.
"""

from flask import abort, flash, redirect, render_template, request, url_for
from flask_login import current_user

from ..extensions import db
from ..security import can_create_task, current_actor
from ..tasks.queries import get_task, task_number
from ..tasks.sprints import BACKLOG
from ..tasks.triage import (
    accept_report,
    get_report,
    join_report,
    pending_reports,
    reject_report,
    reviewed_reports,
)
from . import bp
from .access import staff_only, visible_project
from .base import ProjectRuleError
from .forms import JoinForm
from .routes import confirm_operation, page_context
from .sprints import open_sprints


@bp.get("/<int:public_id>/triage")
@staff_only
def triage_page(public_id: int):
    project = _receiver(visible_project(public_id))
    context = page_context(project)

    return render_template(
        "projects/triage.html",
        **context,
        pending=pending_reports(project),
        reviewed=reviewed_reports(project),
        can_review=can_create_task(current_user, project) and not project.solo_lectura,
    )


@bp.route("/<int:public_id>/triage/<int:report_id>/accept", methods=["GET", "POST"])
@staff_only
def triage_accept(public_id: int, report_id: int):
    project, report = _to_review(public_id, report_id)

    if (stopped := _already_reviewed(project, report)) is not None:
        return stopped

    choice = None

    if project.usa_sprints:
        choice = {
            "label": "¿Cuándo se corrige?",
            "options": [(0, f"{BACKLOG}: se planifica después")]
            + [(sprint.id, sprint.nombre) for sprint in open_sprints(project)],
            "suggested": 0,
        }

    def operation(form) -> str:
        task = accept_report(report, form.destino.data or None, actor=current_actor())

        return f"El error es ahora la tarea {task.codigo}, vinculada a su ticket."

    return confirm_operation(
        project,
        operation,
        back=_triage_url(project),
        choice=choice,
        heading="Aceptar el error",
        message=(
            f"Se crea la tarea «{report.titulo}», vinculada al ticket "
            f"#{report.ticket.public_id} y con su prioridad."
        ),
        button="Aceptar",
    )


@bp.route("/<int:public_id>/triage/<int:report_id>/reject", methods=["GET", "POST"])
@staff_only
def triage_reject(public_id: int, report_id: int):
    project, report = _to_review(public_id, report_id)

    if (stopped := _already_reviewed(project, report)) is not None:
        return stopped

    def operation(form) -> str:
        reject_report(report, form.motivo.data, actor=current_actor())

        return "El error fue rechazado. Quien lo escaló ve el motivo en su ticket."

    return confirm_operation(
        project,
        operation,
        back=_triage_url(project),
        heading="Rechazar el error",
        message=f"«{report.titulo}» no se corregirá en este proyecto.",
        button="Rechazar",
        danger=True,
        ask_reason=True,
        reason_required=True,
        reason_hint="Lo lee en el ticket quien lo escaló.",
    )


@bp.route("/<int:public_id>/triage/<int:report_id>/join", methods=["GET", "POST"])
@staff_only
def triage_join(public_id: int, report_id: int):
    """Es el mismo error que ya trata una tarea del proyecto."""
    project, report = _to_review(public_id, report_id)

    if (stopped := _already_reviewed(project, report)) is not None:
        return stopped

    form = JoinForm()

    if form.validate_on_submit():
        number = task_number(form.tarea.data)
        task = get_task(number) if number else None

        try:
            join_report(report, task, actor=current_actor())
            db.session.commit()
        except ProjectRuleError as error:
            db.session.rollback()
            form.tarea.errors = [str(error)]
        else:
            flash(f"El ticket quedó vinculado a {task.codigo}.", "success")

            return redirect(_triage_url(project))

    return render_template(
        "projects/triage_join.html",
        project=project,
        report=report,
        form=form,
        back=_triage_url(project),
    )


# --- Piezas comunes --------------------------------------------------------------------------


def _receiver(project):
    if not project.usa_versiones:
        abort(404)

    return project


def _to_review(public_id: int, report_id: int):
    """El proyecto y el error, si la persona lo puede revisar."""
    project = _receiver(visible_project(public_id))

    if not can_create_task(current_user, project):
        abort(403)

    report = get_report(project, report_id)

    if report is None:
        abort(404)

    return project, report


def _already_reviewed(project, report):
    """Al abrir la página de uno que otra persona ya revisó. Al confirmar lo comprueba el
    servicio, con el proyecto bloqueado."""
    if request.method != "GET" or report.pendiente:
        return None

    flash(f"Ese error ya fue {report.estado_nombre.lower()}.", "warning")

    return redirect(_triage_url(project))


def _triage_url(project) -> str:
    return url_for("projects.triage_page", public_id=project.public_id)
