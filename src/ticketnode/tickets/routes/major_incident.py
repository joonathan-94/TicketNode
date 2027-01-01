"""La pantalla de un incidente masivo (docs/06, RN-299)."""

from flask import abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from ...cleaning import parse_int
from ...extensions import db
from ...models import TicketKind
from ...models.incidente_masivo import MAX_NOTICE_LENGTH
from ...security import can_edit_ticket, current_actor
from .. import bp
from ..major_incidents import (
    active_for,
    declare,
    pending_tickets,
    resolve_together,
    retire,
)
from ..service import TicketRuleError
from .common import visible_ticket_or_404


def _incident_or_404(public_id: str):
    ticket = visible_ticket_or_404(public_id)

    if not can_edit_ticket(current_user):
        abort(403)

    if ticket.tipo != TicketKind.INCIDENTE:
        abort(404)

    return ticket


def _back(ticket):
    return redirect(url_for("tickets.major_incident", public_id=ticket.public_id))


@bp.get("/<public_id>/major-incident")
@login_required
def major_incident(public_id: str):
    ticket = _incident_or_404(public_id)
    current = active_for(ticket)

    return render_template(
        "tickets/major_incident.html",
        ticket=ticket,
        incident=current,
        pending=pending_tickets(ticket) if current else [],
        max_notice=MAX_NOTICE_LENGTH,
    )


@bp.post("/<public_id>/major-incident")
@login_required
def declare_major_incident(public_id: str):
    ticket = _incident_or_404(public_id)

    try:
        changed = declare(ticket, request.form.get("aviso", ""), actor=current_actor())
        db.session.commit()
    except TicketRuleError as error:
        db.session.rollback()
        flash(str(error), "error")
    else:
        if changed:
            flash("El aviso ya se muestra a todas las personas.", "success")

    return _back(ticket)


@bp.post("/<public_id>/major-incident/retire")
@login_required
def retire_major_incident(public_id: str):
    ticket = _incident_or_404(public_id)

    if retire(ticket, actor=current_actor()):
        db.session.commit()
        flash("Aviso retirado.", "success")

    return _back(ticket)


@bp.post("/<public_id>/major-incident/resolve")
@login_required
def resolve_major_incident(public_id: str):
    ticket = _incident_or_404(public_id)

    if active_for(ticket) is None:
        abort(404)

    versions = {
        number: parse_int(request.form.get(f"version-{number}"))
        for number in map(parse_int, request.form.getlist("ticket"))
        if number
    }

    try:
        if not request.form.get("confirmo"):
            raise TicketRuleError("Confirma que revisaste la lista.")

        result = resolve_together(
            ticket, versions, request.form.get("solucion", ""), actor=current_actor()
        )
        db.session.commit()
    except TicketRuleError as error:
        db.session.rollback()
        flash(str(error), "error")

        return _back(ticket)

    if result.resolved:
        flash(f"Tickets resueltos: {len(result.resolved)}.", "success")

    for number, reason in result.skipped:
        flash(f"#{number} no se resolvió. {reason}", "warning")

    return redirect(url_for("tickets.detail", public_id=ticket.public_id))
