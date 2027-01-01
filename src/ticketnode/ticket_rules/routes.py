from flask import abort, flash, redirect, render_template, request, url_for

from ..extensions import db
from ..models import Categoria, Estado, Grupo, Prioridad, ReglaTicket, Ticket, Ubicacion
from ..models.regla_ticket import RuleTrigger
from ..security import RoleCode, current_actor, roles_required
from ..sla.periods import current_time
from ..sla.work_calendar import resolve_work_calendar
from ..tickets.assignment import list_escalation_technicians
from ..tickets.queries import active_state_condition
from . import bp
from .engine import conditions
from .forms import ConfirmForm, TicketRuleForm
from .service import (
    TicketRuleInvalid,
    broken,
    list_rules,
    remove_rule,
    save_rule,
    switch_rule,
    waiting_states,
)
from .timed import due_at, waiting

admin_only = roles_required(RoleCode.ADMINISTRADOR)
# Cuántos tickets se muestran al probar una regla.
PREVIEW = 20


@bp.get("")
@admin_only
def list_page():
    rows = [(rule, broken(rule)) for rule in list_rules()]

    return render_template("ticket_rules/list.html", rows=rows, form=ConfirmForm())


@bp.route("/new", methods=["GET", "POST"])
@admin_only
def new():
    form = TicketRuleForm()

    if request.method == "GET":
        form.orden.data = "10"

    timed = request.args.get("tipo") == "tiempo"

    return _form_page(
        form, None, RuleTrigger.TIEMPO_EN_ESTADO if timed else RuleTrigger.AL_CREAR
    )


@bp.route("/<int:rule_id>/edit", methods=["GET", "POST"])
@admin_only
def edit(rule_id: int):
    rule = _get_or_404(rule_id)

    return _form_page(TicketRuleForm(obj=rule), rule, RuleTrigger(rule.disparador))


@bp.get("/<int:rule_id>")
@admin_only
def detail(rule_id: int):
    """Qué haría: los tickets en trabajo que cumplen sus condiciones, sin cambiar nada."""
    rule = _get_or_404(rule_id)

    if rule.disparador == RuleTrigger.TIEMPO_EN_ESTADO:
        return _timed_detail(rule)

    query = (
        db.select(Ticket)
        .join(Estado, Estado.id == Ticket.estado_id)
        .where(Ticket.activo, active_state_condition(), *conditions(rule))
    )
    total = db.session.scalar(db.select(db.func.count()).select_from(query.subquery()))
    tickets = list(db.session.scalars(query.order_by(Ticket.id.desc()).limit(PREVIEW)))

    return render_template(
        "ticket_rules/detail.html",
        rule=rule,
        broken=broken(rule),
        tickets=tickets,
        total=total,
        form=ConfirmForm(),
    )


def _timed_detail(rule: ReglaTicket):
    """Los que están en ese estado, separados según si ya pasaron el plazo."""
    clock = resolve_work_calendar().clock
    now = current_time()
    late, pending = [], []

    for ticket_id, entered in db.session.execute(waiting(rule)):
        (late if due_at(clock, entered, rule.horas) <= now else pending).append(ticket_id)

    tickets = db.session.scalars(
        db.select(Ticket).where(Ticket.id.in_(late)).order_by(Ticket.id.desc()).limit(PREVIEW)
    )

    return render_template(
        "ticket_rules/detail.html",
        rule=rule,
        broken=False,
        tickets=list(tickets),
        total=len(late),
        pending=len(pending),
        form=ConfirmForm(),
    )


@bp.post("/<int:rule_id>/switch")
@admin_only
def switch(rule_id: int):
    rule = _get_or_404(rule_id)

    if ConfirmForm().validate_on_submit():
        on = request.form.get("encender") == "1"
        switch_rule(rule, on, actor=current_actor())
        db.session.commit()
        flash("La regla quedó encendida." if on else "La regla quedó apagada.", "success")

    return redirect(url_for("ticket_rules.list_page"))


@bp.route("/<int:rule_id>/remove", methods=["GET", "POST"])
@admin_only
def remove(rule_id: int):
    rule = _get_or_404(rule_id)
    form = ConfirmForm()

    if form.validate_on_submit():
        remove_rule(rule, actor=current_actor())
        db.session.commit()
        flash(f"Se quitó «{rule.nombre}». Lo que hizo se conserva.", "success")

        return redirect(url_for("ticket_rules.list_page"))

    return render_template("ticket_rules/remove.html", rule=rule, form=form)


def _get_or_404(rule_id: int) -> ReglaTicket:
    rule = db.session.get(ReglaTicket, rule_id)

    if rule is None or not rule.activo:
        abort(404)

    return rule


def _form_page(form, rule, trigger):
    if form.validate_on_submit():
        try:
            saved = save_rule(rule, form.raw(), actor=current_actor(), trigger=trigger)
            db.session.commit()
        except TicketRuleInvalid as error:
            db.session.rollback()

            for name, message in error.problems.items():
                form[name].errors = [message]
        else:
            flash("Se guardó la regla.", "success")

            return redirect(url_for("ticket_rules.detail", rule_id=saved.id))

    return render_template(
        "ticket_rules/form.html",
        form=form,
        rule=rule,
        timed=trigger == RuleTrigger.TIEMPO_EN_ESTADO,
        states=[(str(state.id), state.nombre_visible) for state in waiting_states()],
        categories=_choices(Categoria, Categoria.orden, rule and rule.categoria_id),
        priorities=_choices(Prioridad, Prioridad.nivel, rule and rule.prioridad_id),
        locations=_choices(Ubicacion, Ubicacion.nombre, rule and rule.ubicacion_id),
        groups=_choices(Grupo, Grupo.nombre, rule and rule.grupo_id),
        technicians=[
            (str(user.id), f"{user.nombre} {user.apellido}")
            for user in list_escalation_technicians()
        ],
    )


def _choices(model, order, current) -> list[tuple[str, str]]:
    found = db.session.scalars(
        db.select(model).where(db.or_(model.activo.is_(True), model.id == current)).order_by(order)
    )

    return [(str(each.id), each.nombre) for each in found]
