"""Las pantallas de los turnos de un grupo. Las usa quien puede cambiar sus técnicos."""

from flask import abort, flash, redirect, render_template, request, url_for

from ..absences.queries import periods_between
from ..cleaning import parse_int
from ..extensions import db
from ..formatting import local_day
from ..models import ReemplazoTurno, Turno, UsuarioGrupo
from ..security import RoleCode, current_actor, has_any_role
from ..sla.periods import current_time
from ..tasks.cadence import WEEKDAYS
from . import bp
from .routes import _require_members_permission, _visible_group_or_404, area_only
from .shift_forms import ConfirmForm, ReplacementForm, ShiftForm
from .shifts import (
    ShiftInvalid,
    add_replacement,
    list_shifts,
    remove_replacement,
    remove_shift,
    save_shift,
    shifts_enabled,
    upcoming,
)


@bp.get("/<int:group_id>/shifts")
@area_only
def shift_list(group_id: int):
    return _list_page(_group_or_404(group_id))


@bp.route("/<int:group_id>/shifts/new", methods=["GET", "POST"])
@area_only
def new_shift(group_id: int):
    return _form_page(_group_or_404(group_id), None)


@bp.route("/<int:group_id>/shifts/<int:shift_id>/edit", methods=["GET", "POST"])
@area_only
def edit_shift(group_id: int, shift_id: int):
    group = _group_or_404(group_id)

    return _form_page(group, _shift_or_404(group, shift_id))


@bp.route("/<int:group_id>/shifts/<int:shift_id>/remove", methods=["GET", "POST"])
@area_only
def delete_shift(group_id: int, shift_id: int):
    group = _group_or_404(group_id)
    shift = _shift_or_404(group, shift_id)
    form = ConfirmForm()

    if form.validate_on_submit():
        remove_shift(shift, actor=current_actor())
        db.session.commit()
        flash(f"Se quitó el turno «{shift.nombre}».", "success")

        return redirect(url_for("groups.shift_list", group_id=group.id))

    return render_template("groups/shift_remove.html", group=group, shift=shift, form=form)


@bp.post("/<int:group_id>/shifts/<int:shift_id>/replacements/add")
@area_only
def add_shift_replacement(group_id: int, shift_id: int):
    group = _group_or_404(group_id)
    shift = _shift_or_404(group, shift_id)
    form = ReplacementForm()

    if form.validate_on_submit():
        try:
            add_replacement(
                shift,
                form.raw(),
                _technicians(group),
                actor=current_actor(),
                today=local_day(current_time()),
            )
            db.session.commit()
        except ShiftInvalid as error:
            db.session.rollback()
            flash(str(error), "error")
        else:
            flash("Se guardó el reemplazo.", "success")

    return redirect(url_for("groups.shift_list", group_id=group.id))


@bp.post("/<int:group_id>/shifts/<int:shift_id>/replacements/<int:replacement_id>/remove")
@area_only
def delete_shift_replacement(group_id: int, shift_id: int, replacement_id: int):
    group = _group_or_404(group_id)
    shift = _shift_or_404(group, shift_id)
    replacement = db.session.get(ReemplazoTurno, replacement_id)

    if replacement is None or replacement.turno_id != shift.id or not replacement.activo:
        abort(404)

    if ConfirmForm().validate_on_submit():
        remove_replacement(replacement, shift, actor=current_actor())
        db.session.commit()
        flash("Se quitó el reemplazo.", "success")

    return redirect(url_for("groups.shift_list", group_id=group.id))


def _group_or_404(group_id: int):
    # Apagados, las pantallas no existen.
    if not shifts_enabled():
        abort(404)

    group = _visible_group_or_404(group_id)
    _require_members_permission(group)

    if not group.activo:
        abort(404)

    return group


def _shift_or_404(group, shift_id: int) -> Turno:
    shift = db.session.get(Turno, shift_id)

    if shift is None or shift.grupo_id != group.id or not shift.activo:
        abort(404)

    return shift


def _technicians(group) -> list:
    members = db.session.scalars(
        db.select(UsuarioGrupo).where(
            UsuarioGrupo.grupo_id == group.id, UsuarioGrupo.fecha_fin.is_(None)
        )
    )
    people = [m.usuario for m in members]

    return sorted(
        (p for p in people if p.activo and has_any_role(p, RoleCode.TECNICO)),
        key=lambda p: (p.nombre, p.apellido, p.id),
    )


def _list_page(group):
    today = local_day(current_time())
    slots = upcoming(group.id, today)
    people = {person.id for slot in slots for person in slot.people}
    away = periods_between(people, today, slots[-1].day) if slots else {}
    shifts = list_shifts(group.id)
    replacements = {
        shift.id: [r for r in shift.reemplazos if r.activo and r.fecha >= today]
        for shift in shifts
    }

    return render_template(
        "groups/shifts.html",
        group=group,
        shifts=shifts,
        replacements=replacements,
        slots=[
            (
                slot,
                [
                    (p, any(a.first <= slot.day <= a.last for a in away.get(p.id, ())))
                    for p in slot.people
                ],
            )
            for slot in slots
        ],
        technicians=[(str(p.id), f"{p.nombre} {p.apellido}") for p in _technicians(group)],
        replacement_form=ReplacementForm(),
        form=ConfirmForm(),
        weekdays=WEEKDAYS,
    )


def _form_page(group, shift):
    form = ShiftForm(obj=shift)
    members = _technicians(group)
    order = {
        person.id: parse_int(request.form.get(f"orden_{person.id}"), maximum=999)
        for person in members
    }

    if request.method == "GET" and shift is not None:
        form.dias_semana.data = list(shift.dias)
        form.hora_inicio.data = f"{shift.hora_inicio:%H:%M}"
        form.hora_fin.data = f"{shift.hora_fin:%H:%M}"
        form.rota_cada.data = str(shift.rota_cada or "")
        form.fecha_inicio.data = str(shift.fecha_inicio or "")
        form.personas.data = [each.usuario_id for each in shift.personas]
        order = {each.usuario_id: each.posicion for each in shift.personas}

    if form.validate_on_submit():
        try:
            save_shift(shift, group, form.raw() | {"orden": order}, members, actor=current_actor())
            db.session.commit()
        except ShiftInvalid as error:
            db.session.rollback()

            for name, message in error.problems.items():
                form[name].errors = [message]
        else:
            flash("Se guardó el turno.", "success")

            return redirect(url_for("groups.shift_list", group_id=group.id))

    return render_template(
        "groups/shift_form.html",
        group=group,
        shift=shift,
        form=form,
        members=members,
        order=order,
        weekdays=list(enumerate(WEEKDAYS, start=1)),
    )
