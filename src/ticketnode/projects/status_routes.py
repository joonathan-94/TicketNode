"""Cómo van los proyectos: contarlo, el panel y el informe para imprimir (EVO-29; docs/06, RN-234 a
RN-238)."""

from flask import flash, redirect, render_template, request, url_for
from flask_login import current_user

from .. import settings
from ..configuration import value_of
from ..extensions import db
from ..models import ProjectHealth
from ..models.actualizacion_estado import MAX_STATUS_TEXT_LENGTH
from ..pagination import paginate_list
from ..query_params import choice_arg, page_arg
from ..security import current_actor
from ..sla.periods import current_time
from ..tasks.progress import project_progress
from ..tasks.queries import (
    project_milestones,
    tasks_needing_attention,
    top_level_tasks,
)
from ..tasks.workdays import Workdays
from . import bp, queries
from .access import leads_only, managed_project, staff_only, visible_project
from .base import ProjectDataError, ProjectRuleError
from .baselines import list_baselines
from .forms import StatusForm
from .health import project_health
from .overview import ALL, OVERVIEW_VIEWS, load_overview
from .raid import open_threats
from .routes import page_context
from .status_updates import latest_update, publish_status, status_updates

PAGE_SIZE = 25
# Cuántos hitos trae el informe.
REPORT_MILESTONES = 10
# Y cuántos riesgos y problemas abiertos.
REPORT_THREATS = 10


# --- El panel --------------------------------------------------------------------------------


@bp.get("/overview")
@leads_only
def overview_page():
    groups = queries.list_groups()
    group_id = choice_arg("grupo", groups)
    now = current_time()
    overview = load_overview(current_user, now, group_id=group_id)
    view = request.args.get("vista", ALL)
    view = view if view in OVERVIEW_VIEWS else ALL

    return render_template(
        "projects/overview.html",
        overview=overview,
        pagination=paginate_list(overview.of(view), PAGE_SIZE),
        view=view,
        # Las que no tienen ninguno no se ofrecen, salvo la elegida.
        views=[
            (key, item.label)
            for key, item in OVERVIEW_VIEWS.items()
            if overview.counts[key] or key in (ALL, view)
        ],
        groups=[(group.id, group.nombre) for group in groups],
        group_id=group_id,
        inactive_days=value_of(settings.INACTIVE_PROJECT_DAYS),
        limits=health_limits(),
    )


def health_limits() -> dict:
    """Los umbrales vigentes, para explicar de dónde sale el color."""
    return {
        "risk_percent": value_of(settings.PROJECT_RISK_OVERDUE_PERCENT),
        "late_percent": value_of(settings.PROJECT_LATE_OVERDUE_PERCENT),
        "risk_days": value_of(settings.PROJECT_RISK_DRIFT_DAYS),
        "late_days": value_of(settings.PROJECT_LATE_DRIFT_DAYS),
    }


# --- Contar cómo va --------------------------------------------------------------------------


@bp.get("/<int:public_id>/updates")
@staff_only
def updates_page(public_id: int):
    project = visible_project(public_id)

    return render_template(
        "projects/updates.html",
        **page_context(project),
        pagination=status_updates(project, page_arg()),
    )


@bp.route("/<int:public_id>/updates/new", methods=["GET", "POST"])
@staff_only
def update_new(public_id: int):
    project = managed_project(public_id)
    back = url_for("projects.detail", public_id=public_id)

    if project.solo_lectura:
        flash("Este proyecto no admite cambios mientras esté terminado o archivado.", "error")

        return redirect(back)

    form = StatusForm()

    if form.validate_on_submit():
        try:
            publish_status(project, form.salud.data, form.texto.data, actor=current_actor())
            db.session.commit()
        except ProjectDataError as error:
            db.session.rollback()
            form.add_problems(error)
        except ProjectRuleError as error:
            db.session.rollback()
            flash(str(error), "error")

            return redirect(back)
        else:
            flash("Publicaste cómo va el proyecto.", "success")

            return redirect(back)

    context = page_context(project)
    workdays = Workdays()
    health = project_health(
        project, project_progress(project, workdays), context["today"], workdays
    )

    if request.method == "GET":
        # La calculada queda elegida: quien publica la confirma o la cambia.
        form.salud.data = health.level

    return render_template(
        "projects/update_form.html",
        project=project,
        form=form,
        health=health,
        options=list(ProjectHealth),
        max_text=MAX_STATUS_TEXT_LENGTH,
        back=back,
    )


# --- El informe ------------------------------------------------------------------------------


@bp.get("/<int:public_id>/report")
@staff_only
def report_page(public_id: int):
    """El proyecto en una hoja, para una reunión: se lee en la pantalla y se imprime."""
    project = visible_project(public_id)
    context = page_context(project)
    today = context["today"]
    workdays = Workdays()
    progress = project_progress(project, workdays)

    return render_template(
        "projects/report.html",
        **context,
        now=current_time(),
        progress=progress,
        health=project_health(project, progress, today, workdays),
        update=latest_update(project),
        baseline=next(iter(list_baselines(project)), None),
        milestones=project_milestones(project, today, count=REPORT_MILESTONES),
        tasks=top_level_tasks(project),
        attention=tasks_needing_attention(project, today),
        threats=[] if project.solo_lectura else open_threats(project, REPORT_THREATS),
    )
