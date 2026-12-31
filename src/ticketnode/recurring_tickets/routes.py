from flask import abort, flash, redirect, render_template, request, url_for

from ..extensions import db
from ..formatting import local_day
from ..models import Categoria, Frequency, Grupo, Prioridad, TicketRecurrente, Ubicacion
from ..models.tarea_recurrente import FREQUENCY_LABELS, MAX_REPEAT_EVERY
from ..security import RoleCode, current_actor, roles_required
from ..sla.periods import current_time
from ..tasks.cadence import WEEKDAYS, cadence_text
from ..tasks.workdays import Workdays
from . import bp
from .forms import ConfirmForm, RecurringTicketForm
from .service import (
    RecurringError,
    creation_day,
    list_recurring,
    pause_recurring,
    remove_recurring,
    save_recurring,
)

managers_only = roles_required(RoleCode.SUPERVISOR, RoleCode.ADMINISTRADOR)


@bp.get("")
@managers_only
def list_page():
    workdays = Workdays()
    rows = [
        (item, cadence_text(item), creation_day(item, workdays)) for item in list_recurring()
    ]

    return render_template("recurring_tickets/list.html", rows=rows, form=ConfirmForm())


@bp.route("/new", methods=["GET", "POST"])
@managers_only
def new():
    form = RecurringTicketForm()

    if request.method == "GET":
        form.frecuencia.data = Frequency.SEMANAL.value
        form.cada.data = "1"
        form.fecha_inicio.data = local_day(current_time()).isoformat()

    return _form_page(form, None)


@bp.route("/<int:item_id>/edit", methods=["GET", "POST"])
@managers_only
def edit(item_id: int):
    item = _get_or_404(item_id)

    return _form_page(RecurringTicketForm(obj=item), item)


@bp.post("/<int:item_id>/switch")
@managers_only
def switch(item_id: int):
    item = _get_or_404(item_id)

    if ConfirmForm().validate_on_submit():
        paused = request.form.get("pausar") == "1"
        pause_recurring(item, paused, actor=current_actor())
        db.session.commit()
        flash("Quedó en pausa." if paused else "Quedó en marcha.", "success")

    return redirect(url_for("recurring_tickets.list_page"))


@bp.route("/<int:item_id>/remove", methods=["GET", "POST"])
@managers_only
def remove(item_id: int):
    item = _get_or_404(item_id)
    form = ConfirmForm()

    if form.validate_on_submit():
        remove_recurring(item, actor=current_actor())
        db.session.commit()
        flash(f"Se quitó «{item.titulo}». Sus tickets se conservan.", "success")

        return redirect(url_for("recurring_tickets.list_page"))

    return render_template("recurring_tickets/remove.html", item=item, form=form)


def _get_or_404(item_id: int) -> TicketRecurrente:
    item = db.session.get(TicketRecurrente, item_id)

    if item is None or not item.activo:
        abort(404)

    return item


def _form_page(form, item):
    if form.validate_on_submit():
        try:
            save_recurring(item, form.raw(), actor=current_actor())
            db.session.commit()
        except RecurringError as error:
            db.session.rollback()

            for name, message in error.problems.items():
                form[name].errors = [message]
        else:
            flash("Se guardó el ticket programado.", "success")

            return redirect(url_for("recurring_tickets.list_page"))

    return render_template(
        "recurring_tickets/form.html",
        form=form,
        item=item,
        categories=_choices(Categoria, Categoria.orden, item and item.categoria_id),
        priorities=_choices(Prioridad, Prioridad.nivel, item and item.prioridad_id),
        locations=_choices(Ubicacion, Ubicacion.nombre, item and item.ubicacion_id),
        groups=_choices(Grupo, Grupo.nombre, item and item.grupo_id),
        frequencies=[(code.value, label) for code, label in FREQUENCY_LABELS.items()],
        weekdays=list(enumerate(WEEKDAYS, start=1)),
        max_every=MAX_REPEAT_EVERY,
    )


def _choices(model, order, current) -> list[tuple[str, str]]:
    """Las opciones activas, y la que ya tenía aunque se haya desactivado."""
    found = db.session.scalars(
        db.select(model).where(db.or_(model.activo.is_(True), model.id == current)).order_by(order)
    )

    return [(str(each.id), each.nombre) for each in found]
