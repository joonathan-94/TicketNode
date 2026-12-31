"""El registro de riesgos, supuestos, problemas y decisiones de un proyecto (EVO-56; docs/06, RN-246 a
RN-249).

Lo lee quien ve el proyecto. Registra quien participa en él o lo gestiona, y cada elemento lo cambia
quien lo registró, quien lo tiene a su cargo o quien gestiona el proyecto.
"""

from flask import abort, flash, redirect, render_template, request, url_for
from flask_login import current_user

from ..extensions import db
from ..models import RaidState, RaidType
from ..models.registro_raid import (
    IMPACT_LABELS,
    MAX_RAID_TEXT_LENGTH,
    MAX_RAID_TITLE_LENGTH,
    PROBABILITY_LABELS,
    RAID_KINDS,
)
from ..query_params import int_arg, page_arg
from ..security import can_contribute, can_edit_raid, current_actor
from . import bp
from .access import staff_only, visible_project
from .base import ProjectDataError, ProjectRuleError
from .forms import RaidCloseForm, RaidForm
from .history import raid_events, shown_event
from .raid import (
    RAID_VIEWS,
    RaidFilters,
    close_raid,
    eligible_people,
    get_raid,
    list_raid,
    raid_counts,
    register_raid,
    reopen_raid,
    update_raid,
)
from .routes import confirm_operation, page_context, stop_if_read_only, turn_back


@bp.get("/<int:public_id>/raid")
@staff_only
def raid_list_page(public_id: int):
    project = visible_project(public_id)
    context = page_context(project)
    view = request.args.get("ver")
    filters = RaidFilters(
        kind=_kind_arg(), view=view if view in RAID_VIEWS else RaidFilters().view
    )
    who = {"user": current_user, "today": context["today"]}
    by_kind, by_view = raid_counts(project, filters, **who)

    return render_template(
        "projects/raid/index.html",
        **context,
        pagination=list_raid(project, filters, page_arg(), **who),
        kinds=RAID_KINDS,
        views=RAID_VIEWS,
        filters=filters,
        by_kind=by_kind,
        by_view=by_view,
    )


@bp.get("/<int:public_id>/raid/<int:number>")
@staff_only
def raid_page(public_id: int, number: int):
    project = visible_project(public_id)
    item = _item_or_404(project, number)

    return render_template(
        "projects/raid/detail.html",
        **page_context(project),
        item=item,
        events=[shown_event(entry) for entry in raid_events(item)],
        can_edit=not project.solo_lectura and can_edit_raid(current_user, item),
        happened=item.estado == RaidState.OCURRIDO,
    )


@bp.route("/<int:public_id>/raid/new", methods=["GET", "POST"])
@staff_only
def raid_new(public_id: int):
    project = visible_project(public_id)

    if not can_contribute(current_user, project):
        abort(403)

    back = url_for("projects.raid_list_page", public_id=public_id)

    if (stopped := stop_if_read_only(project, back)) is not None:
        return stopped

    kind = _kind_arg() or RaidType.RIESGO
    form = RaidForm()

    if request.method == "GET":
        _start_from(project, form)

    if form.validate_on_submit():
        try:
            item = register_raid(project, kind, form.raw(), actor=current_actor())
            db.session.commit()
        except ProjectDataError as error:
            db.session.rollback()
            form.add_problems(error)
        except ProjectRuleError as error:
            return turn_back(back, error)
        else:
            flash(f"{item.nombre} quedó en el registro.", "success")

            return redirect(_url(project, item))

    return _form_page(project, form, kind, back)


def _start_from(project, form: RaidForm) -> None:
    """Un riesgo que ocurrió (`desde`) pasa a ser un problema con lo que ya se sabía de él."""
    number = int_arg("desde")
    source = get_raid(project, number) if number else None

    if source is not None:
        form.titulo.data = source.titulo
        form.detalle.data = source.resultado or source.detalle
        form.impacto.process_data(source.impacto)

        if source.responsable_id in dict(eligible_people(project)):
            form.responsable_id.process_data(source.responsable_id)


@bp.route("/<int:public_id>/raid/<int:number>/edit", methods=["GET", "POST"])
@staff_only
def raid_edit(public_id: int, number: int):
    project, item = _editable(public_id, number)
    back = _url(project, item)

    if (stopped := stop_if_read_only(project, back)) is not None:
        return stopped

    if not item.abierto:
        flash(f"{item.nombre} ya está cerrado: vuelve a abrirlo para cambiarlo.", "error")

        return redirect(back)

    form = RaidForm(obj=item)

    if form.validate_on_submit():
        try:
            changed = update_raid(
                item, form.raw(), actor=current_actor(), expected_version=form.version.data
            )
            db.session.commit()
        except ProjectDataError as error:
            db.session.rollback()
            form.add_problems(error)
        except ProjectRuleError as error:
            return turn_back(back, error)
        else:
            flash(
                f"{item.nombre} fue actualizado." if changed else "No había cambios que guardar.",
                "success",
            )

            return redirect(back)

    return _form_page(project, form, RaidType(item.tipo), back, item)


def _form_page(project, form: RaidForm, kind: RaidType, back: str, item=None):
    return render_template(
        "projects/raid/form.html",
        project=project,
        item=item,
        form=form,
        kind=kind,
        info=RAID_KINDS[kind],
        kinds=RAID_KINDS,
        back=back,
        people=[(str(key), name) for key, name in eligible_people(project, item)],
        probabilities=[(str(key), name) for key, name in PROBABILITY_LABELS.items()],
        impacts=[(str(key), name) for key, name in IMPACT_LABELS.items()],
        max_title=MAX_RAID_TITLE_LENGTH,
        max_text=MAX_RAID_TEXT_LENGTH,
    )


@bp.route("/<int:public_id>/raid/<int:number>/close", methods=["GET", "POST"])
@staff_only
def raid_close(public_id: int, number: int):
    project, item = _editable(public_id, number)
    back = _url(project, item)

    if (stopped := stop_if_read_only(project, back)) is not None:
        return stopped

    if not item.abierto:
        flash(f"{item.nombre} ya está cerrado.", "error")

        return redirect(back)

    form = RaidCloseForm()

    if form.validate_on_submit():
        try:
            close_raid(
                item,
                form.estado.data,
                form.resultado.data,
                actor=current_actor(),
                expected_version=form.version.data,
            )
            db.session.commit()
        except ProjectDataError as error:
            db.session.rollback()
            form.add_problems(error)
        except ProjectRuleError as error:
            return turn_back(back, error)
        else:
            flash(f"{item.nombre}: {item.estado_nombre.lower()}.", "success")

            return redirect(back)
    elif request.method == "GET":
        form.version.data = item.version

    return render_template(
        "projects/raid/close.html",
        project=project,
        item=item,
        form=form,
        back=back,
        max_text=MAX_RAID_TEXT_LENGTH,
    )


@bp.route("/<int:public_id>/raid/<int:number>/reopen", methods=["GET", "POST"])
@staff_only
def raid_reopen(public_id: int, number: int):
    project, item = _editable(public_id, number)

    def operation(_form) -> str:
        reopen_raid(item, actor=current_actor())

        return f"{item.nombre} está abierto otra vez."

    return confirm_operation(
        project,
        operation,
        back=_url(project, item),
        heading=f"Volver a abrir: {item.nombre.lower()}",
        message=f"«{item.titulo}» vuelve a lo pendiente. En qué había quedado sigue en su historial.",
        button="Volver a abrir",
    )


# --- Piezas comunes --------------------------------------------------------------------------


def _kind_arg() -> RaidType | None:
    kind = request.args.get("tipo")

    return RaidType(kind) if kind in RAID_KINDS else None


def _item_or_404(project, number: int):
    item = get_raid(project, number)

    if item is None:
        abort(404)

    return item


def _editable(public_id: int, number: int):
    project = visible_project(public_id)
    item = _item_or_404(project, number)

    if not can_edit_raid(current_user, item):
        abort(403)

    return project, item


def _url(project, item) -> str:
    return url_for("projects.raid_page", public_id=project.public_id, number=item.numero)
