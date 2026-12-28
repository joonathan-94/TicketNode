"""Las reglas de un proyecto y sus tareas que se repiten (EVO-57; docs/06, RN-250 a RN-257).

Las ve quien ve el proyecto: explican por qué una tarea cambió o apareció sola. Las reglas las define
quien lo gestiona; una tarea que se repite la programa quien participa, y la cambia quien la programó
o quien gestiona el proyecto.
"""

from flask import abort, flash, g, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy.orm import joinedload

from ..extensions import db
from ..formatting import local_day
from ..models import EjecucionAutomatizacion, Frequency
from ..models.automatizacion import MAX_RULE_NAME_LENGTH
from ..models.tarea import MAX_TASK_DESCRIPTION_LENGTH, MAX_TASK_TITLE_LENGTH
from ..models.tarea_recurrente import (
    FREQUENCY_LABELS,
    MAX_REPEAT_EVERY,
    MAX_REPEAT_WORKDAYS,
)
from ..query_params import page_arg
from ..security import can_contribute, can_edit_recurring, current_actor
from ..sla.periods import current_time
from ..tasks.automation import try_rule
from ..tasks.cadence import WEEKDAYS, cadence_text
from ..tasks.queries import list_priorities, list_task_types
from ..tasks.recurring import FIELDS as RECURRING_FIELDS
from ..tasks.recurring import (
    add_recurring,
    created_so_far,
    creation_day,
    first_text,
    get_recurring,
    list_recurring,
    pause_recurring,
    remove_recurring,
    update_recurring,
)
from ..tasks.workdays import Workdays
from . import bp
from .access import managed_project, staff_only, visible_project
from .base import ProjectDataError, ProjectRuleError, full_name
from .forms import RecurringForm, RowForm, RuleForm
from .labels import active_labels
from .routes import confirm_operation, page_context, stop_if_read_only, turn_back
from .rules import (
    action_texts,
    add_rule,
    condition_texts,
    get_rule,
    last_runs,
    list_rules,
    raw_rule,
    remove_rule,
    rule_choices,
    runs_of,
    stale_parts,
    switch_rule,
    update_rule,
    when_text,
)

PAGE = "projects.automation_page"

# Cuántas reglas se cuentan una por una después de un cambio.
TOLD_RUNS = 3


@bp.get("/<int:public_id>/automation")
@staff_only
def automation_page(public_id: int):
    project = visible_project(public_id)
    items = list_recurring(project)
    workdays = Workdays()

    return render_template(
        "projects/automation/index.html",
        **page_context(project),
        rules=[(rule, _told(rule), stale_parts(project, rule)) for rule in list_rules(project)],
        runs=last_runs(project),
        items=[(item, cadence_text(item), creation_day(item, workdays)) for item in items],
        created=created_so_far(project),
        editable={
            item.id
            for item in items
            if not project.solo_lectura and can_edit_recurring(current_user, item)
        },
    )


def _told(rule) -> dict:
    return {
        "when": when_text(rule),
        "conditions": condition_texts(rule),
        "actions": list(action_texts(rule).values()),
    }


def _url(project, anchor: str | None = None) -> str:
    return url_for(PAGE, public_id=project.public_id, _anchor=anchor)


# --- Reglas ----------------------------------------------------------------------------------


@bp.get("/<int:public_id>/rules/<int:rule_id>")
@staff_only
def rule_page(public_id: int, rule_id: int):
    """La regla, qué haría ahora mismo y lo que ha hecho."""
    project = visible_project(public_id)
    rule = _rule_or_404(project, rule_id)

    return render_template(
        "projects/automation/rule.html",
        **page_context(project),
        rule=rule,
        told=_told(rule),
        problems=stale_parts(project, rule),
        trial=None if project.solo_lectura else try_rule(rule),
        pagination=runs_of(rule, page_arg()),
    )


@bp.route("/<int:public_id>/rules/new", methods=["GET", "POST"])
@staff_only
def rule_new(public_id: int):
    project = managed_project(public_id)
    form = RuleForm()

    return _rule_form(
        project,
        form,
        None,
        lambda: add_rule(project, form.raw(), actor=current_actor()),
        "La regla quedó creada y apagada. Mira qué haría y enciéndela cuando quieras.",
    )


@bp.route("/<int:public_id>/rules/<int:rule_id>/edit", methods=["GET", "POST"])
@staff_only
def rule_edit(public_id: int, rule_id: int):
    project = managed_project(public_id)
    rule = _rule_or_404(project, rule_id)
    form = RuleForm(data={**raw_rule(rule), "version": rule.version})

    return _rule_form(
        project,
        form,
        rule,
        lambda: update_rule(
            rule, form.raw(), actor=current_actor(), expected_version=form.version.data
        ),
        "La regla se actualizó.",
    )


def _rule_form(project, form: RuleForm, rule, save, success: str):
    back = _url(project) if rule is None else _rule_url(project, rule)

    if (stopped := stop_if_read_only(project, back)) is not None:
        return stopped

    if form.validate_on_submit():
        try:
            saved = save()
            db.session.commit()
        except ProjectDataError as error:
            db.session.rollback()
            form.add_problems(error)
        except ProjectRuleError as error:
            return turn_back(back, error)
        else:
            if saved:
                flash(success, "success")
            else:
                flash("No había cambios que guardar.", "warning")

            return redirect(back if rule else _rule_url(project, saved))

    return render_template(
        "projects/automation/rule_form.html",
        project=project,
        rule=rule,
        form=form,
        back=back,
        choices=rule_choices(project, rule),
        max_name=MAX_RULE_NAME_LENGTH,
    )


@bp.post("/<int:public_id>/rules/<int:rule_id>/switch")
@staff_only
def rule_switch(public_id: int, rule_id: int):
    """`valor=si` la enciende."""
    project = managed_project(public_id)
    rule = _rule_or_404(project, rule_id)
    form = RowForm()
    form.validate()
    on = form.valor.data == "si"

    try:
        changed = switch_rule(rule, on, actor=current_actor())
        db.session.commit()
    except ProjectRuleError as error:
        return turn_back(_rule_url(project, rule), error)

    if changed:
        flash(
            f"La regla «{rule.nombre}» está encendida: actúa desde ahora."
            if on
            else f"La regla «{rule.nombre}» está apagada.",
            "success",
        )

    return redirect(_rule_url(project, rule))


@bp.route("/<int:public_id>/rules/<int:rule_id>/remove", methods=["GET", "POST"])
@staff_only
def rule_remove(public_id: int, rule_id: int):
    project = managed_project(public_id)
    rule = _rule_or_404(project, rule_id)

    def operation(_form) -> str:
        remove_rule(rule, actor=current_actor())

        return f"La regla «{rule.nombre}» se quitó."

    return confirm_operation(
        project,
        operation,
        back=_url(project),
        heading="Quitar regla",
        message=f"«{rule.nombre}» deja de actuar y sale de la lista. Lo que hizo no se deshace.",
        button="Quitar",
        danger=True,
    )


def _rule_or_404(project, rule_id: int):
    rule = get_rule(project, rule_id)

    if rule is None:
        abort(404)

    return rule


def _rule_url(project, rule) -> str:
    return url_for("projects.rule_page", public_id=project.public_id, rule_id=rule.id)


@bp.after_app_request
def tell_rules(response):
    """Le dice a la persona lo que hicieron las reglas por el cambio que acaba de hacer: no recibe
    aviso de ello. Se lee de la base de datos: si el cambio se deshizo, no hay nada que contar."""
    run_ids = g.pop("rule_runs", None)

    if run_ids and response.status_code < 400:
        for text in _runs_texts(run_ids):
            flash(text, "success")

    return response


def _runs_texts(run_ids: list[int]) -> list[str]:
    runs = db.session.scalars(
        db.select(EjecucionAutomatizacion)
        .where(EjecucionAutomatizacion.id.in_(run_ids))
        .options(
            joinedload(EjecucionAutomatizacion.regla), joinedload(EjecucionAutomatizacion.tarea)
        )
        .order_by(EjecucionAutomatizacion.id)
    ).all()

    if len(runs) > TOLD_RUNS:
        tasks = len({run.tarea_id for run in runs})
        where = "la tarea" if tasks == 1 else f"{tasks} tareas"

        return [f"Las reglas del proyecto actuaron {len(runs)} veces en {where}."]

    return [
        f"La regla «{run.regla.nombre}» actuó en {run.tarea.codigo}: {', '.join(run.hecho)}."
        for run in runs
    ]


# --- Tareas que se repiten -------------------------------------------------------------------


@bp.route("/<int:public_id>/recurring/new", methods=["GET", "POST"])
@staff_only
def recurring_new(public_id: int):
    project = visible_project(public_id)

    if not can_contribute(current_user, project):
        abort(403)

    form = RecurringForm()

    if request.method == "GET":
        form.frecuencia.data = Frequency.SEMANAL.value
        form.cada.data = "1"
        form.plazo.data = "0"
        form.fecha_inicio.data = local_day(current_time()).isoformat()

    return _recurring_form(
        project,
        form,
        None,
        lambda people: add_recurring(project, form.raw(), actor=current_actor(), **people),
    )


@bp.route("/<int:public_id>/recurring/<int:item_id>/edit", methods=["GET", "POST"])
@staff_only
def recurring_edit(public_id: int, item_id: int):
    project, item = _editable(public_id, item_id)
    form = RecurringForm(
        data={
            **{name: getattr(item, name) for name in (*RECURRING_FIELDS, "version")},
            "responsables": [user.id for user in item.responsables],
            "etiquetas": [label.id for label in item.etiquetas],
        }
    )

    return _recurring_form(
        project,
        form,
        item,
        lambda people: update_recurring(
            item,
            form.raw(),
            actor=current_actor(),
            expected_version=form.version.data,
            **people,
        ),
    )


def _recurring_form(project, form: RecurringForm, item, save):
    back = _url(project, "se-repiten")

    if (stopped := stop_if_read_only(project, back)) is not None:
        return stopped

    if form.validate_on_submit():
        people = {"assignee_ids": form.responsables.data, "label_ids": form.etiquetas.data}

        try:
            saved = save(people)
            db.session.commit()
        except ProjectDataError as error:
            db.session.rollback()
            form.add_problems(error)
        except ProjectRuleError as error:
            return turn_back(back, error)
        else:
            if saved:
                current = item or saved
                verb = "cambió" if item else "quedó programada"
                flash(f"«{current.titulo}» {verb}. {_next_text(current)}", "success")
            else:
                flash("No había cambios que guardar.", "warning")

            return redirect(back)

    return render_template(
        "projects/automation/recurring_form.html",
        project=project,
        item=item,
        form=form,
        back=back,
        types=_options(list_task_types(item and item.tipo_id)),
        priorities=_options(list_priorities(item and item.prioridad_id)),
        people=_people(project, item),
        labels=[(label.id, label.nombre) for label in active_labels(project)],
        frequencies=[(code.value, label) for code, label in FREQUENCY_LABELS.items()],
        weekdays=[(number, name.capitalize()) for number, name in enumerate(WEEKDAYS, start=1)],
        max_title=MAX_TASK_TITLE_LENGTH,
        max_description=MAX_TASK_DESCRIPTION_LENGTH,
        max_every=MAX_REPEAT_EVERY,
        max_days=MAX_REPEAT_WORKDAYS,
    )


def _next_text(item) -> str:
    return first_text(item) if item.en_marcha else "Sigue en pausa."


def _options(items) -> list[tuple[str, str]]:
    return [
        (str(item.id), item.nombre + ("" if item.activo else " (desactivado)")) for item in items
    ]


def _people(project, item) -> list[tuple[int, str]]:
    """Quienes participan y quien ya estaba, aunque haya salido: guardar no lo quita sin querer."""
    people = {
        member.usuario_id: full_name(member.usuario)
        for member in project.miembros_vigentes
        if member.usuario.activo
    }

    for user in item.responsables if item else []:
        people.setdefault(user.id, f"{full_name(user)} (ya no participa)")

    return list(people.items())


@bp.post("/<int:public_id>/recurring/<int:item_id>/switch")
@staff_only
def recurring_switch(public_id: int, item_id: int):
    """`valor=no` la pausa."""
    project, item = _editable(public_id, item_id)
    form = RowForm()
    form.validate()
    paused = form.valor.data != "si"

    try:
        changed = pause_recurring(item, paused, actor=current_actor())
        db.session.commit()
    except ProjectRuleError as error:
        return turn_back(_url(project, "se-repiten"), error)

    if changed:
        flash(
            f"«{item.titulo}» está en pausa: no crea tareas hasta que la reanudes."
            if paused
            else f"«{item.titulo}» sigue en marcha. {first_text(item)}",
            "success",
        )

    return redirect(_url(project, "se-repiten"))


@bp.route("/<int:public_id>/recurring/<int:item_id>/remove", methods=["GET", "POST"])
@staff_only
def recurring_remove(public_id: int, item_id: int):
    project, item = _editable(public_id, item_id)

    def operation(_form) -> str:
        remove_recurring(item, actor=current_actor())

        return f"«{item.titulo}» ya no se repite."

    return confirm_operation(
        project,
        operation,
        back=_url(project, "se-repiten"),
        heading="Quitar tarea que se repite",
        message=f"«{item.titulo}» deja de crearse. Las tareas que ya creó se conservan.",
        button="Quitar",
        danger=True,
    )


def _editable(public_id: int, item_id: int):
    project = visible_project(public_id)
    item = get_recurring(project, item_id)

    if item is None:
        abort(404)

    if not can_edit_recurring(current_user, item):
        abort(403)

    return project, item
