"""Las pantallas de las ausencias (docs/11, 41.1 nonies)."""

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from ..extensions import db
from ..formatting import local_day
from ..models import Ausencia, DayPart
from ..models.ausencia import (
    ABSENCE_REASON_LABELS,
    DAY_PART_LABELS,
    MAX_ABSENCE_DETAIL_LENGTH,
)
from ..query_params import int_arg, page_arg
from ..security import (
    STAFF_ROLES,
    RoleCode,
    can_manage_absences_of,
    can_manage_assignments,
    can_view_absence,
    current_actor,
    has_any_role,
    roles_required,
)
from ..sla.periods import current_time
from ..tasks.workdays import Workdays
from ..tickets.queries import list_group_options
from .forms import AbsenceForm, CancelForm
from .queries import (
    MINE,
    PAST,
    TEAM,
    AbsenceFilters,
    active_ticket_counts,
    list_absences,
    list_managed_people,
)
from .service import (
    AbsenceDataError,
    AbsenceRuleError,
    cancel_absence,
    create_absence,
    update_absence,
)

bp = Blueprint("absences", __name__, url_prefix="/absences")

staff_only = roles_required(*STAFF_ROLES)


@bp.get("")
@staff_only
def index():
    user = current_actor()
    who = _who_options(user)
    filters = _read_filters(who)
    today = local_day(current_time())
    pagination, rows = list_absences(user, filters, today, page_arg())
    # Quien puede repartir tickets ve cuántos quedan pendientes; de lo que ya pasó, no hace falta.
    can_reassign = can_manage_assignments(user) and filters.when != PAST

    return render_template(
        "absences/list.html",
        pagination=pagination,
        rows=rows,
        filters=filters,
        filtered=filters != AbsenceFilters(),
        who_options=who,
        today=today,
        workdays=Workdays(),
        can_reassign=can_reassign,
        tickets=active_ticket_counts({row.person.id for row in rows}) if can_reassign else {},
        past=filters.when == PAST,
    )


def _who_options(user) -> list[tuple[str, str]]:
    options = [(MINE, "Solo yo")]

    if has_any_role(user, RoleCode.SUPERVISOR):
        options.append((TEAM, "Mi equipo"))

    return options + [
        (str(group.id), f"Grupo {group.nombre}") for group in list_group_options() if group.activo
    ]


def _read_filters(who_options) -> AbsenceFilters:
    who = request.args.get("quien", "")

    return AbsenceFilters(
        text=request.args.get("q", "").strip(),
        who=who if who in dict(who_options) else "",
        when=PAST if request.args.get("cuando") == PAST else "",
    )


@bp.route("/new", methods=["GET", "POST"])
@staff_only
def new_absence():
    user = current_actor()
    people = list_managed_people(user)
    form = AbsenceForm()

    if request.method == "GET":
        form.jornada.data = DayPart.COMPLETA.value
        asked = int_arg("persona")
        form.usuario_id.data = asked if asked in {person.id for person in people} else None

    # Quien solo gestiona las suyas no elige a nadie.
    if len(people) == 1:
        form.usuario_id.data = user.id

    if form.validate_on_submit():
        try:
            absence = create_absence(form.usuario_id.data, form.raw(), actor=user)
            db.session.commit()
        except AbsenceDataError as error:
            db.session.rollback()
            form.add_problems(error)
        else:
            flash(f"Se registró la ausencia {absence.periodo.text}.", "success")
            _say_pending_tickets(user, absence)

            return redirect(url_for("absences.index"))

    return _form_page(form, people=people if len(people) > 1 else [])


def _say_pending_tickets(user, absence: Ausencia) -> None:
    """La ausencia no toca los tickets: se dice cuántos hay para que alguien los reparta."""
    if absence.fecha_fin < local_day(current_time()):
        return

    pending = active_ticket_counts([absence.usuario_id]).get(absence.usuario_id, 0)

    if not pending:
        return

    tickets = "1 ticket en trabajo" if pending == 1 else f"{pending} tickets en trabajo"
    assigned = "sigue asignado" if pending == 1 else "siguen asignados"
    who = "Tienes" if absence.usuario_id == user.id else f"{absence.usuario.nombre} tiene"
    how = (
        "Puedes repartirlos desde «Reasignación»."
        if can_manage_assignments(user)
        else "Si hace falta, tu Supervisor puede repartirlos."
    )
    flash(f"{who} {tickets}, que {assigned}. {how}", "warning")


@bp.route("/<int:absence_id>/edit", methods=["GET", "POST"])
@staff_only
def edit_absence(absence_id: int):
    absence = _managed_or_stop(absence_id)
    form = AbsenceForm(obj=absence)

    if form.validate_on_submit():
        try:
            changed = update_absence(
                absence, form.raw(), actor=current_actor(), expected_version=form.version.data
            )
            db.session.commit()
        except AbsenceDataError as error:
            db.session.rollback()
            form.add_problems(error)
        except AbsenceRuleError as error:
            return _stop(error)
        else:
            if changed:
                flash(f"La ausencia quedó {absence.periodo.text}.", "success")
            else:
                flash("No había cambios que guardar.", "warning")

            return redirect(url_for("absences.index"))

    return _form_page(form, absence=absence)


@bp.route("/<int:absence_id>/cancel", methods=["GET", "POST"])
@staff_only
def cancel(absence_id: int):
    absence = _managed_or_stop(absence_id)
    form = CancelForm(obj=absence)

    if form.validate_on_submit():
        try:
            cancel_absence(absence, actor=current_actor(), expected_version=form.version.data)
            db.session.commit()
        except AbsenceRuleError as error:
            return _stop(error)

        flash("La ausencia fue anulada.", "success")

        return redirect(url_for("absences.index"))

    return render_template("absences/cancel.html", absence=absence, form=form)


def _managed_or_stop(absence_id: int) -> Ausencia:
    """404 si no la puede ver y 403 si la ve, pero no la gestiona."""
    absence = db.session.get(Ausencia, absence_id)

    if absence is None:
        abort(404)

    user = current_actor()

    if can_manage_absences_of(user, absence.usuario):
        # Una anulada sigue hasta el servicio solo al enviar: ahí se explica qué pasó.
        if absence.anulada and request.method == "GET":
            abort(404)

        return absence

    abort(403 if can_view_absence(user, absence, local_day(current_time())) else 404)


def _stop(error: AbsenceRuleError):
    db.session.rollback()
    flash(str(error), "error")

    return redirect(url_for("absences.index"))


def _form_page(form: AbsenceForm, *, absence: Ausencia | None = None, people=()):
    return render_template(
        "absences/form.html",
        form=form,
        absence=absence,
        people=[
            (person.id, f"{person.apellido}, {person.nombre} ({person.username})")
            for person in people
        ],
        reasons=[(code.value, label) for code, label in ABSENCE_REASON_LABELS.items()],
        parts=[(code.value, label) for code, label in DAY_PART_LABELS.items()],
        max_detail=MAX_ABSENCE_DETAIL_LENGTH,
    )
