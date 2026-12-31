"""Cambiar varios tickets del listado a la vez (RN-291): elegir en el listado, decir qué
cambia y ver el resultado. Funciona sin JavaScript."""

from flask import abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from ...catalogs.service import list_priorities
from ...cleaning import MAX_REASON_LENGTH, parse_int
from ...extensions import db
from ...models import Ticket
from ...security import can_manage_assignments, current_actor
from .. import bp
from ..assignment import list_escalation_technicians
from ..bulk import MAX_BULK_TICKETS, change_tickets
from ..queries import list_group_options
from ..service import TicketRuleError


@bp.post("/bulk")
@login_required
def bulk_review():
    _only_managers()

    return _review(_ticket_ids())


@bp.post("/bulk/apply")
@login_required
def bulk_apply():
    _only_managers()
    ids = _ticket_ids()

    try:
        result = change_tickets(
            current_actor(),
            ids,
            group_id=parse_int(request.form.get("grupo")),
            technician_id=parse_int(request.form.get("tecnico")),
            priority_id=parse_int(request.form.get("prioridad")),
            reason=request.form.get("motivo", ""),
        )
    except TicketRuleError as error:
        db.session.rollback()
        flash(str(error), "error")

        return _review(ids)

    db.session.commit()

    return render_template("tickets/bulk_result.html", result=result)


def _only_managers() -> None:
    if not can_manage_assignments(current_user):
        abort(403)


def _ticket_ids() -> list[int]:
    """Los ids marcados, sin repetir (la tabla y las tarjetas envían el mismo)."""
    values = (parse_int(raw) for raw in request.form.getlist("tickets"))

    return sorted({value for value in values if value is not None})


def _review(ids: list[int]):
    tickets = list(
        db.session.scalars(
            db.select(Ticket)
            .where(Ticket.id.in_(ids[:MAX_BULK_TICKETS]), Ticket.activo.is_(True))
            .options(db.joinedload(Ticket.estado), db.joinedload(Ticket.prioridad))
            .order_by(Ticket.id)
        )
    )

    if not tickets:
        flash("Marca al menos un ticket del listado.", "warning")

        return redirect(url_for("tickets.list_tickets_page"))

    return render_template(
        "tickets/bulk.html",
        tickets=tickets,
        groups=[group for group in list_group_options() if group.activo],
        technicians=list_escalation_technicians(),
        priorities=list_priorities("activo"),
        chosen=request.form,
        max_reason=MAX_REASON_LENGTH,
    )
