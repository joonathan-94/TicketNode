"""El tiempo dedicado a un ticket (RN-292); solo para el personal."""

from datetime import UTC, datetime

from flask import abort, render_template, request
from flask_login import current_user, login_required

from ...cleaning import parse_int
from ...formatting import local_day
from ...models.registro_tiempo import MAX_ENTRY_MINUTES, MAX_TIME_NOTE_LENGTH
from ...query_params import int_arg
from ...security import current_actor
from .. import bp
from ..time_entries import (
    can_correct_time,
    can_log_time,
    list_entries,
    log_time,
    void_time,
)
from .common import run_ticket_operation, ticket_is_closed, visible_ticket_or_404

PAGE_ENDPOINT = "tickets.time_page"


def _staff_ticket(public_id: str):
    ticket = visible_ticket_or_404(public_id)

    if not can_log_time(current_user):
        abort(403)

    return ticket


@bp.get("/<public_id>/time")
@login_required
def time_page(public_id: str):
    ticket = _staff_ticket(public_id)
    entries = list_entries(ticket)
    closed = ticket_is_closed(ticket)
    editable = set() if closed else {e.id for e in entries if can_correct_time(current_user, e)}
    chosen = int_arg("corregir")

    return render_template(
        "tickets/time.html",
        ticket=ticket,
        entries=entries,
        total=sum(entry.minutos for entry in entries),
        editable=editable,
        correcting=next((e for e in entries if e.id == chosen and e.id in editable), None),
        is_closed=closed,
        today=local_day(datetime.now(UTC)),
        first_day=local_day(ticket.fecha_creacion),
        max_minutes=MAX_ENTRY_MINUTES,
        max_note=MAX_TIME_NOTE_LENGTH,
    )


@bp.post("/<public_id>/time/add")
@login_required
def add_time(public_id: str):
    ticket = _staff_ticket(public_id)

    return run_ticket_operation(
        ticket,
        lambda: log_time(
            ticket,
            actor=current_actor(),
            minutes=request.form.get("minutos"),
            day=request.form.get("fecha"),
            note=request.form.get("nota", ""),
            replaces_id=parse_int(request.form.get("corrige")),
        ),
        "Tiempo registrado.",
        back=PAGE_ENDPOINT,
    )


@bp.post("/<public_id>/time/<int:entry_id>/void")
@login_required
def void_time_entry(public_id: str, entry_id: int):
    ticket = _staff_ticket(public_id)

    return run_ticket_operation(
        ticket,
        lambda: void_time(ticket, entry_id, actor=current_actor()),
        "Registro anulado.",
        back=PAGE_ENDPOINT,
    )
