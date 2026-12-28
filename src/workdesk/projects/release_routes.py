"""Las versiones de un proyecto y sus notas (docs/06, RN-216 a RN-218).

Las ve quien ve el proyecto y las administra quien lo gestiona. En un proyecto clásico o personal
estas páginas no existen.
"""

import re
import unicodedata

from flask import Response, abort, flash, redirect, render_template, request, url_for

from ..extensions import db
from ..formatting import local_day
from ..models.version_proyecto import (
    MAX_RELEASE_DESCRIPTION_LENGTH,
    MAX_RELEASE_NAME_LENGTH,
    MAX_RELEASE_NOTES_LENGTH,
)
from ..rich_text import text_blocks
from ..security import current_actor
from . import bp
from .access import managed_project, return_url, staff_only, visible_project
from .base import ProjectDataError, ProjectRuleError, count_tasks
from .forms import NotesForm, ReleaseForm
from .releases import (
    create_release,
    discard_release,
    exported_notes,
    get_release,
    list_releases,
    planned_releases,
    publish_blocker,
    publish_release,
    release_loads,
    release_notes,
    release_tasks,
    save_notes,
    unfinished,
    update_release,
)
from .routes import confirm_operation, page_context


@bp.get("/<int:public_id>/releases")
@staff_only
def releases_page(public_id: int):
    project = _with_releases(visible_project(public_id))
    context = page_context(project)
    releases = list_releases(project)

    return render_template(
        "projects/releases.html",
        **context,
        planned=[release for release in releases if release.planificada],
        published=[release for release in releases if release.publicada],
        loads=release_loads(releases),
        can_plan=_can_plan(context),
    )


@bp.get("/<int:public_id>/releases/<int:number>")
@staff_only
def release_page(public_id: int, number: int):
    project = _with_releases(visible_project(public_id))
    release = _release_or_404(project, number)
    context = page_context(project)
    tasks = release_tasks(release)

    return render_template(
        "projects/release.html",
        **context,
        release=release,
        load=release_loads([release])[release.id],
        tasks=tasks,
        notes=text_blocks(release_notes(release, tasks)),
        can_plan=_can_plan(context),
    )


@bp.route("/<int:public_id>/releases/new", methods=["GET", "POST"])
@staff_only
def release_new(public_id: int):
    project = _with_releases(managed_project(public_id))

    return _form_page(
        project,
        ReleaseForm(),
        lambda form: "La versión "
        + create_release(project, form.raw(), actor=current_actor()).nombre
        + " fue creada. Elige ahora qué saldrá en ella.",
        back=_list_url(project),
    )


@bp.route("/<int:public_id>/releases/<int:number>/edit", methods=["GET", "POST"])
@staff_only
def release_edit(public_id: int, number: int):
    project = _with_releases(managed_project(public_id))
    release = _release_or_404(project, number)

    if request.method == "GET" and not release.planificada:
        flash(
            f"La versión {release.nombre} ya está {release.estado_nombre.lower()}: sus datos ya no "
            "cambian.",
            "error",
        )

        return redirect(_back(project, release))

    def save(form) -> str:
        changed = update_release(
            release, form.raw(), actor=current_actor(), expected_version=form.version.data
        )

        return (
            f"La versión {release.nombre} fue actualizada."
            if changed
            else "No había cambios que guardar."
        )

    return _form_page(
        project, ReleaseForm(obj=release), save, back=_back(project, release), release=release
    )


def _form_page(project, form: ReleaseForm, save, *, back: str, release=None):
    if form.validate_on_submit():
        try:
            message = save(form)
            db.session.commit()
        except ProjectDataError as error:
            db.session.rollback()
            form.add_problems(error)
        except ProjectRuleError as error:
            return _stop(back, error)
        else:
            flash(message, "success")

            return redirect(back)

    return render_template(
        "projects/release_form.html",
        project=project,
        release=release,
        form=form,
        back=back,
        max_name=MAX_RELEASE_NAME_LENGTH,
        max_description=MAX_RELEASE_DESCRIPTION_LENGTH,
    )


# --- Notas -----------------------------------------------------------------------------------


@bp.route("/<int:public_id>/releases/<int:number>/notes", methods=["GET", "POST"])
@staff_only
def release_notes_edit(public_id: int, number: int):
    project = _with_releases(managed_project(public_id))
    release = _release_or_404(project, number)
    back = _release_url(project, release)

    if not release.planificada:
        flash("Las notas de una versión publicada o descartada ya no cambian.", "error")

        return redirect(back)

    form = NotesForm(obj=release)

    if form.validate_on_submit():
        try:
            save_notes(
                release,
                form.notas.data or "",
                actor=current_actor(),
                expected_version=form.version.data,
            )
            db.session.commit()
        except ProjectDataError as error:
            db.session.rollback()
            form.add_problems(error)
        except ProjectRuleError as error:
            return _stop(back, error)
        else:
            flash("Las notas fueron guardadas.", "success")

            return redirect(back)
    elif request.method == "GET":
        form.notas.data = release_notes(release, release_tasks(release))

    return render_template(
        "projects/release_notes.html",
        project=project,
        release=release,
        form=form,
        back=back,
        max_notes=MAX_RELEASE_NOTES_LENGTH,
    )


@bp.route("/<int:public_id>/releases/<int:number>/notes/reset", methods=["GET", "POST"])
@staff_only
def release_notes_reset(public_id: int, number: int):
    """Descarta lo corregido: las notas vuelven a salir de las tareas hechas."""
    project = _with_releases(managed_project(public_id))
    release = _release_or_404(project, number)

    def operation(_form) -> str:
        # Quien confirma acepta perder lo corregido, sea de quien sea: no hay versión que comparar.
        save_notes(release, None, actor=current_actor(), expected_version=release.version)

        return "Las notas vuelven a generarse con las tareas hechas."

    return confirm_operation(
        project,
        operation,
        back=_release_url(project, release),
        heading=f"Volver a generar las notas de {release.nombre}",
        message="Se pierde lo que se corrigió a mano y las notas vuelven a salir de las tareas hechas.",
        button="Volver a generar",
        danger=True,
    )


@bp.get("/<int:public_id>/releases/<int:number>/notes/download")
@staff_only
def release_notes_download(public_id: int, number: int):
    """Las notas en Markdown: se leen bien como texto y se pueden pegar en otra parte."""
    project = _with_releases(visible_project(public_id))
    release = _release_or_404(project, number)
    text = exported_notes(
        release,
        release_notes(release, release_tasks(release)),
        local_day(release.fecha_terminada) if release.publicada else None,
    )

    return text_download(text, f"notas-{project.codigo}", release.nombre, release.numero)


def text_download(text: str, prefix: str, name: str, number: int) -> Response:
    """Un texto como archivo `.md`. En su nombre van solo caracteres que cualquier sistema acepta;
    si no queda ninguno, `number`."""
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    safe = re.sub(r"[^A-Za-z0-9._-]+", "-", plain)[:80].strip("-.")
    response = Response(text, mimetype="text/markdown")
    response.headers["Content-Disposition"] = (
        f'attachment; filename="{prefix}-{safe or number}.md"'
    )
    response.headers["Cache-Control"] = "no-store"

    return response


# --- Publicar y descartar --------------------------------------------------------------------


@bp.route("/<int:public_id>/releases/<int:number>/publish", methods=["GET", "POST"])
@staff_only
def release_publish(public_id: int, number: int):
    project = _with_releases(managed_project(public_id))
    release = _release_or_404(project, number)
    back = _release_url(project, release)
    load = release_loads([release])[release.id]
    blocker = publish_blocker(release, load)

    # Al confirmar lo vuelve a comprobar el servicio, con el proyecto bloqueado.
    if request.method == "GET" and blocker is not None:
        flash(blocker, "error")

        return redirect(back)

    pending = unfinished(release_tasks(release))
    choice = None

    if pending:
        others = [other for other in planned_releases(project) if other.id != release.id]
        choice = {
            "label": "¿En qué versión saldrá lo que quedó sin terminar?",
            "options": [(other.id, other.nombre) for other in others] + [(0, "Sin versión")],
            "names": [f"{task.codigo} {task.titulo}" for task in pending],
            "suggested": others[0].id if others else 0,
        }

    def operation(form) -> str:
        publish_release(release, form.destino.data, actor=current_actor())

        return f"La versión {release.nombre} fue publicada."

    return confirm_operation(
        project,
        operation,
        back=back,
        choice=choice,
        heading=f"Publicar la versión {release.nombre}",
        message=(
            f"Sale con {count_tasks(load.done)}. Sus notas quedan guardadas y ya no cambian, y se avisa "
            "a quienes atienden los tickets que esperaban algo de ella."
            + (f" {count_tasks(len(pending)).capitalize()} sin terminar:" if pending else "")
        ),
        button="Publicar",
    )


@bp.route("/<int:public_id>/releases/<int:number>/discard", methods=["GET", "POST"])
@staff_only
def release_discard(public_id: int, number: int):
    project = _with_releases(managed_project(public_id))
    release = _release_or_404(project, number)

    if request.method == "GET" and not release.planificada:
        flash(
            f"La versión {release.nombre} ya está {release.estado_nombre.lower()}: no se puede "
            "descartar.",
            "error",
        )

        return redirect(_release_url(project, release))

    def operation(_form) -> str:
        discard_release(release, actor=current_actor())

        return f"La versión {release.nombre} fue descartada."

    return confirm_operation(
        project,
        operation,
        back=_list_url(project),
        heading=f"Descartar la versión {release.nombre}",
        message="La versión desaparece del plan y sus tareas quedan sin versión.",
        button="Descartar",
        danger=True,
    )


# --- Piezas comunes --------------------------------------------------------------------------


def _with_releases(project):
    if not project.usa_versiones:
        abort(404)

    return project


def _release_or_404(project, number: int):
    release = get_release(project, number)

    if release is None:
        abort(404)

    return release


def _can_plan(context: dict) -> bool:
    return context["can_manage"] and not context["project"].solo_lectura


def _list_url(project) -> str:
    return url_for("projects.releases_page", public_id=project.public_id)


def _release_url(project, release) -> str:
    return url_for("projects.release_page", public_id=project.public_id, number=release.numero)


def _back(project, release) -> str:
    return return_url(project) or _release_url(project, release)


def _stop(back: str, error: ProjectRuleError):
    db.session.rollback()
    flash(str(error), "error")

    return redirect(back)
