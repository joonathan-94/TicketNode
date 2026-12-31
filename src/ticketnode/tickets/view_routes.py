"""Guardar la vista del listado de tickets que se está mirando, y cambiarla o eliminarla.

Los filtros llegan en la dirección, igual que en el listado, y los lee su misma función.
"""

from flask import Blueprint, abort, flash, redirect, render_template, url_for
from flask_wtf import FlaskForm

from ..extensions import db
from ..models.vista_guardada import MAX_VIEW_NAME_LENGTH
from ..projects.base import ProjectDataError, ProjectRuleError
from ..projects.forms import SavedViewForm
from ..security import STAFF_ROLES, current_actor, roles_required
from .routes.listing import read_listing, view_params
from .saved_views import get_view, rename_view, save_view, saved_view_url

bp = Blueprint("ticket_views", __name__, url_prefix="/tickets/views")
staff_only = roles_required(*STAFF_ROLES)


@bp.route("/new", methods=["GET", "POST"])
@staff_only
def new():
    params = view_params(read_listing())
    back = url_for(
        "tickets.list_tickets_page", **{name: values[0] for name, values in params.items()}
    )

    return _form_page(
        SavedViewForm(),
        lambda form: save_view(current_actor(), form.nombre.data, params),
        "guardada",
        heading="Guardar vista",
        hint="Con la pestaña, los filtros y el orden que se ven ahora.",
        back=back,
    )


@bp.route("/<int:view_id>/edit", methods=["GET", "POST"])
@staff_only
def edit(view_id: int):
    view = _own_view(view_id)

    def rename(form):
        rename_view(view, form.nombre.data)

        return view

    return _form_page(
        SavedViewForm(obj=view),
        rename,
        "actualizada",
        heading="Cambiar el nombre",
        hint=view.nombre,
        back=saved_view_url(view),
    )


def _form_page(form, save, done: str, **context):
    if form.validate_on_submit():
        try:
            view = save(form)
            db.session.commit()
        except ProjectDataError as error:
            db.session.rollback()
            form.add_problems(error)
        except ProjectRuleError as error:
            db.session.rollback()
            flash(str(error), "error")

            return redirect(context["back"])
        else:
            flash(f"Vista «{view.nombre}» {done}.", "success")

            return redirect(saved_view_url(view))

    return render_template(
        "tickets/view_form.html", form=form, max_name=MAX_VIEW_NAME_LENGTH, **context
    )


@bp.post("/<int:view_id>/update")
@staff_only
def update(view_id: int):
    """Guarda en la vista los filtros que se ven ahora."""
    view = _own_view(view_id)

    if not FlaskForm().validate_on_submit():
        abort(400)

    view.parametros = view_params(read_listing())
    db.session.commit()
    flash(f"Vista «{view.nombre}» actualizada.", "success")

    return redirect(saved_view_url(view))


@bp.route("/<int:view_id>/delete", methods=["GET", "POST"])
@staff_only
def delete(view_id: int):
    view = _own_view(view_id)
    form = FlaskForm()

    if form.validate_on_submit():
        name = view.nombre
        db.session.delete(view)
        db.session.commit()
        flash(f"Vista «{name}» eliminada.", "success")

        return redirect(url_for("tickets.list_tickets_page"))

    return render_template(
        "tickets/view_form.html",
        form=form,
        heading="Eliminar vista",
        hint=f"«{view.nombre}» deja de estar en la lista. Los tickets no cambian.",
        back=saved_view_url(view),
        delete=True,
    )


def _own_view(view_id: int):
    view = get_view(current_actor(), view_id)

    if view is None:
        abort(404)

    return view
