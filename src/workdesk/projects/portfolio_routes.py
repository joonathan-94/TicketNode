"""Los portafolios: la lista, la página de cada uno con su hoja de ruta, y cambiarlos (docs/06, RN-239
a RN-242)."""

from flask import abort, flash, redirect, render_template, request, url_for
from flask_login import current_user

from ..extensions import db
from ..formatting import local_day
from ..models import Portafolio, ProjectMethod
from ..models.portafolio import (
    MAX_PORTFOLIO_DESCRIPTION_LENGTH,
    MAX_PORTFOLIO_NAME_LENGTH,
)
from ..query_params import page_arg
from ..security import can_manage_portfolios, can_view_portfolio, current_actor
from ..sla.periods import current_time
from . import bp
from .access import leads_only, staff_only
from .base import ProjectDataError, ProjectRuleError
from .forms import PortfolioForm
from .portfolio_view import get_portfolio, list_portfolios, summaries_of
from .portfolios import (
    create_portfolio,
    project_options,
    set_portfolio_archived,
    update_portfolio,
)
from .roadmap import ALL, PERIOD_LABELS, PERIODS, draw_roadmap

# Cuántos hitos muestra «Próximos hitos».
SHOWN_MILESTONES = 8


def visible_portfolio(portfolio_id: int) -> Portafolio:
    portfolio = get_portfolio(portfolio_id)

    if portfolio is None or not can_view_portfolio(current_user, portfolio):
        abort(404)

    return portfolio


@bp.get("/portfolios")
@staff_only
def portfolios():
    can_manage = can_manage_portfolios(current_user)
    archived = can_manage and request.args.get("vista") == "archivados"
    pagination = list_portfolios(current_user, page_arg(), archived=archived)

    return render_template(
        "projects/portfolios/index.html",
        pagination=pagination,
        summaries=summaries_of(pagination.items, current_user, local_day(current_time())),
        archived=archived,
        can_manage=can_manage,
    )


@bp.get("/portfolios/<int:portfolio_id>")
@staff_only
def portfolio_detail(portfolio_id: int):
    portfolio = visible_portfolio(portfolio_id)
    today = local_day(current_time())
    summary = summaries_of([portfolio], current_user, today)[portfolio.id]
    period = request.args.get("periodo", ALL)
    period = period if period in PERIODS else ALL

    return render_template(
        "projects/portfolios/detail.html",
        portfolio=portfolio,
        summary=summary,
        roadmap=draw_roadmap(summary.projects, today, period),
        period=period,
        periods=PERIOD_LABELS,
        milestones=summary.next_milestones(SHOWN_MILESTONES),
        today=today,
        can_manage=can_manage_portfolios(current_user),
    )


@bp.route("/portfolios/new", methods=["GET", "POST"])
@leads_only
def new_portfolio():
    form = PortfolioForm()

    if form.validate_on_submit():
        try:
            portfolio = create_portfolio(form.raw(), form.proyectos.data, actor=current_actor())
            db.session.commit()
        except ProjectDataError as error:
            db.session.rollback()
            form.add_problems(error)
        else:
            flash(f"Creaste el portafolio «{portfolio.nombre}».", "success")

            return _to_portfolio(portfolio.id)

    return _form_page(form, project_options(current_user))


@bp.route("/portfolios/<int:portfolio_id>/edit", methods=["GET", "POST"])
@leads_only
def edit_portfolio(portfolio_id: int):
    portfolio = visible_portfolio(portfolio_id)
    form = PortfolioForm(
        data={
            "nombre": portfolio.nombre,
            "descripcion": portfolio.descripcion,
            "proyectos": [project.id for project in portfolio.proyectos],
            "version": portfolio.version,
        }
    )

    if form.validate_on_submit():
        try:
            changed = update_portfolio(
                portfolio,
                form.raw(),
                form.proyectos.data,
                actor=current_actor(),
                expected_version=form.version.data,
            )
            db.session.commit()
        except ProjectDataError as error:
            db.session.rollback()
            form.add_problems(error)
        except ProjectRuleError as error:
            return _stop(portfolio_id, error)
        else:
            if changed:
                flash("El portafolio se actualizó.", "success")
            else:
                flash("No había cambios que guardar.", "warning")

            return _to_portfolio(portfolio_id)

    options = project_options(current_user, portfolio)

    return _form_page(
        form,
        options,
        portfolio=portfolio,
        # Uno que pasó a ser Personal ya no cuenta en el portafolio, así que tampoco se nombra.
        hidden=sum(
            project.id not in options and project.metodologia != ProjectMethod.PERSONAL
            for project in portfolio.proyectos
        ),
    )


@bp.post("/portfolios/<int:portfolio_id>/archive")
@leads_only
def archive_portfolio(portfolio_id: int):
    return _archive(portfolio_id, True, "El portafolio se archivó. Sus proyectos siguen igual.")


@bp.post("/portfolios/<int:portfolio_id>/restore")
@leads_only
def restore_portfolio(portfolio_id: int):
    return _archive(portfolio_id, False, "El portafolio está en uso otra vez.")


# --- Piezas comunes --------------------------------------------------------------------------


def _archive(portfolio_id: int, archived: bool, done: str):
    portfolio = visible_portfolio(portfolio_id)

    try:
        changed = set_portfolio_archived(portfolio, archived, actor=current_actor())
        db.session.commit()
    except ProjectRuleError as error:
        return _stop(portfolio_id, error)

    if changed:
        flash(done, "success")

    return _to_portfolio(portfolio_id)


def _form_page(form: PortfolioForm, options: dict[int, str], **context):
    return render_template(
        "projects/portfolios/form.html",
        form=form,
        options=list(options.items()),
        max_name=MAX_PORTFOLIO_NAME_LENGTH,
        max_description=MAX_PORTFOLIO_DESCRIPTION_LENGTH,
        **context,
    )


def _to_portfolio(portfolio_id: int):
    return redirect(url_for("projects.portfolio_detail", portfolio_id=portfolio_id))


def _stop(portfolio_id: int, error: ProjectRuleError):
    db.session.rollback()
    flash(str(error), "error")

    return _to_portfolio(portfolio_id)
