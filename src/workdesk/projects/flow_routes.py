"""El flujo de un proyecto Kanban o Scrum (docs/06, RN-221 a RN-224). Lo ve quien ve el proyecto."""

from flask import abort, render_template

from ..query_params import int_arg
from ..tasks.workdays import Workdays
from . import bp
from .access import staff_only, visible_project
from .flow_charts import STAGE_NAMES, cycle_chart, flow_chart, group_name, weekly
from .flow_metrics import DEFAULT_PERIOD, PERIODS, project_flow
from .routes import page_context
from .sprint_charts import day_name, short


@bp.get("/<int:public_id>/flow")
@staff_only
def flow_page(public_id: int):
    """Con `?periodo=30`, `90` o `180`, los días que se miran hacia atrás."""
    project = visible_project(public_id)

    if not project.usa_flujo:
        abort(404)

    context = page_context(project)
    period = int_arg("periodo")
    period = period if period in PERIODS else DEFAULT_PERIOD
    flow = project_flow(project, period, today=context["today"], workdays=Workdays())

    return render_template(
        "projects/flow.html",
        **context,
        period=period,
        periods=PERIODS,
        flow=flow,
        diagram=flow and flow_chart(flow),
        table_days=flow and weekly(flow.days),
        cycle_chart=flow and cycle_chart(flow.cycle),
        stage_names=STAGE_NAMES,
        group_name=group_name,
        day_name=day_name,
        short=short,
    )
