from flask import abort, flash, redirect, render_template, request, url_for

from ..extensions import db
from ..models import RespuestaPredefinida
from ..security import RoleCode, current_actor, roles_required
from ..status_filter import VALID_STATUSES
from ..users.forms import ReasonForm
from . import bp
from .forms import ReplyForm
from .service import (
    DuplicateTitleError,
    create_reply,
    list_replies,
    set_reply_active,
    update_reply,
)

managers_only = roles_required(RoleCode.SUPERVISOR, RoleCode.ADMINISTRADOR)


@bp.get("")
@managers_only
def list_page():
    # Un filtro inválido se ignora en lugar de producir un error.
    status = request.args.get("estado", "")
    status = status if status in VALID_STATUSES else ""

    return render_template("replies/list.html", replies=list_replies(status), status=status)


@bp.route("/new", methods=["GET", "POST"])
@managers_only
def new():
    return _form_page(ReplyForm(), None)


@bp.route("/<int:reply_id>/edit", methods=["GET", "POST"])
@managers_only
def edit(reply_id: int):
    reply = _get_or_404(reply_id)

    return _form_page(ReplyForm(obj=reply), reply)


@bp.route("/<int:reply_id>/deactivate", methods=["GET", "POST"])
@managers_only
def deactivate(reply_id: int):
    return _status_page(_get_or_404(reply_id), active=False)


@bp.route("/<int:reply_id>/activate", methods=["GET", "POST"])
@managers_only
def activate(reply_id: int):
    return _status_page(_get_or_404(reply_id), active=True)


def _get_or_404(reply_id: int) -> RespuestaPredefinida:
    reply = db.session.get(RespuestaPredefinida, reply_id)

    if reply is None:
        abort(404)

    return reply


def _form_page(form, reply):
    if form.validate_on_submit():
        data = {"titulo": form.titulo.data, "texto": form.texto.data}

        try:
            if reply is None:
                create_reply(actor=current_actor(), **data)
                changed = True
            else:
                changed = update_reply(reply, actor=current_actor(), **data)

            db.session.commit()
        except DuplicateTitleError:
            form.titulo.errors.append("Ya hay una respuesta con ese título.")
        else:
            if not changed:
                flash("No había cambios que guardar.", "warning")
            else:
                verb = "creó" if reply is None else "guardó"
                flash(f"Se {verb} la respuesta «{data['titulo']}».", "success")

            return redirect(url_for("replies.list_page"))

    return render_template("replies/form.html", form=form, reply=reply)


def _status_page(reply: RespuestaPredefinida, *, active: bool):
    if reply.activo == active:
        flash("La respuesta ya estaba así.", "warning")
        return redirect(url_for("replies.list_page"))

    form = ReasonForm()

    if form.validate_on_submit():
        set_reply_active(reply, active, actor=current_actor(), reason=form.motivo.data)
        db.session.commit()
        verb = "reactivó" if active else "desactivó"
        flash(f"Se {verb} la respuesta «{reply.titulo}».", "success")

        return redirect(url_for("replies.list_page"))

    return render_template("replies/status_confirm.html", reply=reply, form=form, activating=active)
