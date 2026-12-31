from flask import redirect, render_template, request, url_for
from flask_login import current_user, login_required

from ..dashboard import requester_dashboard, staff_dashboard
from ..extensions import db
from ..help import topics_for
from ..models import Estado
from ..reports.charts import flow_chart, percent_delta, time_delta
from ..security import RoleCode, can_manage_help, current_actor, has_any_role
from ..tickets.queries import MAX_SEARCH_LENGTH
from . import bp
from .global_search import search_everything


@bp.get("/")
def index():
    if current_user.is_authenticated:
        return redirect(url_for("main.dashboard"))

    return redirect(url_for("auth.login"))


@bp.get("/dashboard")
@login_required
def dashboard():
    """El dashboard de cada rol: el del Solicitante y el operacional del personal."""
    user = current_actor()

    if has_any_role(user, RoleCode.SOLICITANTE):
        return render_template(
            "main/dashboard_requester.html", data=requester_dashboard(user)
        )

    data = staff_dashboard(user)
    service = data.service

    return render_template(
        "main/dashboard_staff.html",
        data=data,
        flow_chart=flow_chart(data.flow),
        deltas={
            "resolution": time_delta(
                service.resolution.median_seconds,
                service.resolution_before.median_seconds,
                service.resolution_before.resolved.value,
            ),
            "compliance": (
                percent_delta(
                    service.compliance.percent,
                    service.compliance_before.percent,
                    service.compliance_before.total,
                )
                if service.compliance
                else None
            ),
        },
    )


@bp.get("/search")
@login_required
def search_page():
    """Lo que encuentra el buscador superior, agrupado (EVO-40)."""
    user = current_actor()
    query = request.args.get("q", "").strip()[:MAX_SEARCH_LENGTH]
    groups = search_everything(user, query) if query else {}

    return render_template(
        "main/search.html",
        query=query,
        query_max=MAX_SEARCH_LENGTH,
        groups=groups,
        found=any(group.total for group in groups.values()),
    )


@bp.get("/help")
@login_required
def help_page():
    """La ayuda de cada rol. Con `?tema=`, ese va primero: es lo que abre el botón «?»."""
    topics = topics_for(current_actor())
    chosen = next((topic for topic in topics if topic.key == request.args.get("tema")), None)

    return render_template(
        "main/help.html",
        chosen=chosen,
        can_manage_help=can_manage_help(current_actor()),
        topics=[topic for topic in topics if topic is not chosen],
        states=db.session.scalars(db.select(Estado).order_by(Estado.orden)).all(),
    )
