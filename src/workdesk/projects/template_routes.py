"""Las plantillas de proyecto: la galería, su detalle, cambiarlas, archivarlas y guardar un
proyecto como una (docs/06, RN-209). Crear un proyecto con una es `/projects/new?plantilla=…`."""

from flask import abort, flash, redirect, render_template, request, url_for
from flask_login import current_user

from ..extensions import db
from ..models import PlantillaProyecto
from ..models.campo import FIELD_TYPE_LABELS
from ..models.plantilla import MAX_TEMPLATE_DESCRIPTION_LENGTH, MAX_TEMPLATE_NAME_LENGTH
from ..models.proyecto import PROJECT_METHOD_LABELS
from ..query_params import page_arg
from ..security import (
    RoleCode,
    can_manage_templates,
    can_save_as_template,
    current_actor,
    roles_required,
)
from . import bp
from .access import staff_only, visible_project
from .base import ProjectDataError, ProjectRuleError
from .forms import TemplateForm
from .template_content import content_of_project
from .template_view import TemplateView, view_of, views_of
from .templates import (
    TemplateNameTakenError,
    list_templates,
    save_as_template,
    set_archived,
    update_template,
)

managers_only = roles_required(RoleCode.SUPERVISOR, RoleCode.ADMINISTRADOR)


def visible_template(template_id: int) -> PlantillaProyecto:
    """La plantilla, o un 404. Una archivada solo la ve quien puede restaurarla."""
    template = db.session.get(PlantillaProyecto, template_id)

    if template is None or not (template.activo or can_manage_templates(current_user)):
        abort(404)

    return template


@bp.get("/templates")
@staff_only
def templates():
    can_manage = can_manage_templates(current_user)
    method = request.args.get("metodologia", "")
    archived = can_manage and request.args.get("vista") == "archivadas"
    pagination = list_templates(page_arg(), method=method, archived=archived)

    return render_template(
        "projects/templates/index.html",
        pagination=pagination,
        views=views_of(pagination.items),
        methods=PROJECT_METHOD_LABELS,
        method=method if method in PROJECT_METHOD_LABELS else "",
        archived=archived,
        can_manage=can_manage,
    )


@bp.get("/templates/<int:template_id>")
@staff_only
def template_detail(template_id: int):
    template = visible_template(template_id)

    return render_template(
        "projects/templates/detail.html",
        view=view_of(template),
        template=template,
        can_manage=can_manage_templates(current_user),
        field_types=FIELD_TYPE_LABELS,
    )


@bp.route("/templates/<int:template_id>/edit", methods=["GET", "POST"])
@managers_only
def edit_template(template_id: int):
    template = visible_template(template_id)
    form = TemplateForm(obj=template)

    if form.validate_on_submit():
        try:
            changed = update_template(
                template, form.raw(), actor=current_actor(), expected_version=form.version.data
            )
            db.session.commit()
        except ProjectDataError as error:
            db.session.rollback()
            form.add_problems(error)
        except ProjectRuleError as error:
            return _stop(template_id, error)
        else:
            if changed:
                flash("La plantilla se actualizó.", "success")
            else:
                flash("No había cambios que guardar.", "warning")

            return _to_template(template_id)

    return _form_page(form, "projects/templates/edit.html", template=template)


@bp.post("/templates/<int:template_id>/archive")
@managers_only
def archive_template(template_id: int):
    return _archive(template_id, True, "La plantilla se archivó: ya no se ofrece al crear un proyecto.")


@bp.post("/templates/<int:template_id>/restore")
@managers_only
def restore_template(template_id: int):
    return _archive(template_id, False, "La plantilla se puede usar otra vez.")


def _archive(template_id: int, archived: bool, done: str):
    template = visible_template(template_id)

    try:
        changed = set_archived(template, archived, actor=current_actor())
        db.session.commit()
    except ProjectRuleError as error:
        return _stop(template_id, error)

    if changed:
        flash(done, "success")

    return _to_template(template_id)


@bp.route("/<int:public_id>/template", methods=["GET", "POST"])
@managers_only
def save_template(public_id: int):
    """Guarda el proyecto como plantilla. Si el nombre ya existe, ofrece reemplazarla."""
    project = visible_project(public_id)

    if not can_save_as_template(current_user, project):
        abort(403)

    form = TemplateForm()
    taken = None

    if request.method == "GET":
        form.nombre.data = project.nombre[:MAX_TEMPLATE_NAME_LENGTH]

    if form.validate_on_submit():
        try:
            template = save_as_template(
                project, form.raw(), actor=current_actor(), replace_id=form.reemplazar.data
            )
            db.session.commit()
        except TemplateNameTakenError as error:
            db.session.rollback()
            form.add_problems(error)
            taken = error.template
        except ProjectDataError as error:
            db.session.rollback()
            form.add_problems(error)
        except ProjectRuleError as error:
            db.session.rollback()
            flash(str(error), "error")

            return redirect(url_for("projects.detail", public_id=public_id))
        else:
            flash(f"El proyecto se guardó como la plantilla «{template.nombre}».", "success")

            return _to_template(template.id)

    try:
        content = content_of_project(project)
    except ProjectRuleError as error:
        flash(str(error), "error")

        return redirect(url_for("projects.detail", public_id=public_id))

    return _form_page(
        form, "projects/templates/save.html", project=project, taken=taken, view=_preview(content, project)
    )


def _preview(content, project) -> TemplateView:
    """Lo que se guardaría, contado como en una plantilla."""
    return view_of(PlantillaProyecto(metodologia=project.metodologia, estructura=content.dump()))


# --- Piezas comunes --------------------------------------------------------------------------


def _form_page(form: TemplateForm, page: str, **context):
    return render_template(
        page,
        form=form,
        max_name=MAX_TEMPLATE_NAME_LENGTH,
        max_description=MAX_TEMPLATE_DESCRIPTION_LENGTH,
        **context,
    )


def _to_template(template_id: int):
    return redirect(url_for("projects.template_detail", template_id=template_id))


def _stop(template_id: int, error: ProjectRuleError):
    db.session.rollback()
    flash(str(error), "error")

    return _to_template(template_id)
