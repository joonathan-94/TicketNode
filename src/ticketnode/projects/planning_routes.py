"""Guardar una línea base y reprogramar lo que quedó en un día no laboral (docs/06, RN-207). Las dos
cosas las hace quien gestiona el proyecto."""

from urllib.parse import parse_qsl, urlencode, urlsplit

from flask import flash, redirect, render_template, url_for

from ..extensions import db
from ..models.linea_base import MAX_BASELINE_NOTE_LENGTH
from ..security import current_actor
from ..tasks.changes import CALENDAR
from ..tasks.reschedule import reschedule
from ..tasks.scheduling import ShiftsToConfirm
from ..tasks.shift_page import confirmed, moved_text, remember_undo, shifts_page
from . import bp
from .access import managed_project, return_url, staff_only
from .base import ProjectDataError, ProjectRuleError
from .baselines import save_baseline
from .forms import BaselineForm
from .saved_views import BASELINE


def _back(project) -> str:
    return return_url(project) or url_for("projects.gantt_page", public_id=project.public_id)


def _stop(project, error: ProjectRuleError):
    db.session.rollback()
    flash(str(error), "error")

    return redirect(_back(project))


@bp.route("/<int:public_id>/baselines/new", methods=["GET", "POST"])
@staff_only
def baseline_new(public_id: int):
    project = managed_project(public_id)
    form = BaselineForm()

    if form.validate_on_submit():
        try:
            baseline = save_baseline(project, form.nota.data, actor=current_actor())
            db.session.commit()
        except ProjectDataError as error:
            db.session.rollback()
            form.add_problems(error)
        except ProjectRuleError as error:
            return _stop(project, error)
        else:
            flash(f"{baseline.nombre} guardada.", "success")

            return redirect(_comparing(_back(project), baseline.numero))

    return render_template(
        "projects/baseline_form.html",
        project=project,
        form=form,
        back=_back(project),
        max_note=MAX_BASELINE_NOTE_LENGTH,
    )


def _comparing(view: str, number: int) -> str:
    """La misma vista, comparada con esa línea base."""
    target = urlsplit(view)
    params = dict(parse_qsl(target.query)) | {BASELINE: number}

    return f"{target.path}?{urlencode(params)}"


@bp.route("/<int:public_id>/reschedule", methods=["GET", "POST"])
@staff_only
def reschedule_page(public_id: int):
    """Muestra qué se movería; al confirmarlo, lo mueve."""
    project = managed_project(public_id)

    try:
        applied = reschedule(project, actor=current_actor(), confirmed=confirmed())
        db.session.commit()
    except ShiftsToConfirm as asked:
        db.session.rollback()

        return shifts_page(None, asked, back=_back(project), project=project)
    except ProjectRuleError as error:
        return _stop(project, error)

    if applied.result is None:
        flash("Ya no queda ninguna tarea por reprogramar.", "success")
    else:
        remember_undo(applied.result, CALENDAR, {}, applied.events)
        flash(moved_text(applied.moved, more=False).strip(), "undo")

    if applied.warning:
        flash(applied.warning, "warning")

    return redirect(_back(project))
