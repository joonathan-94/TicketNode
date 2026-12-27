"""La carga por semana (docs/11, 41.1 decies): la de las personas a cargo de quien mira y, para un
Técnico, la suya. Una persona cuya carga no se puede ver responde 404, como una que no existe."""

from flask import abort, render_template, request, url_for
from flask_login import current_user

from .. import settings
from ..absences.queries import away_people
from ..configuration import value_of
from ..formatting import local_day
from ..projects.queries import get_project
from ..query_params import choice_arg, int_arg, page_arg
from ..security import can_manage_assignments, can_view_project, current_actor
from ..sla.periods import current_time
from ..tasks.workdays import Workdays
from . import bp
from .routes import staff_only
from .weekly import (
    MAX_SEARCH_LENGTH,
    ROOM_LIMIT,
    TICKET_DAYS,
    LoadFilters,
    list_load_groups,
    list_people,
    load_of,
    person_in_charge,
    short_hours,
)

# Cuántas tareas de una persona se listan. Las horas cuentan todas.
MAX_TASKS = 100


@bp.get("/weekly")
@staff_only
def weekly_page():
    actor = current_actor()
    # Un Técnico solo ve la suya: no hay nada que filtrar.
    can_filter = can_manage_assignments(actor)
    groups = list_load_groups(actor) if can_filter else []
    filters = LoadFilters()

    if can_filter:
        filters = LoadFilters(
            text=request.args.get("q", "").strip()[:MAX_SEARCH_LENGTH],
            group_id=choice_arg("grupo", groups),
            project=_project(),
        )

    pagination = list_people(actor, filters, page_arg())
    workdays = Workdays()
    loads = load_of(pagination.items, actor, local_day(current_time()), workdays)

    return render_template(
        "workload/weekly.html",
        pagination=pagination,
        loads=loads,
        filters=filters,
        groups=[(group.id, group.nombre) for group in groups],
        can_filter=can_filter,
        **_shared(),
    )


@bp.get("/people/<int:person_id>")
@staff_only
def person_page(person_id: int):
    actor = current_actor()
    person = person_in_charge(actor, person_id)

    if person is None:
        abort(404)

    today = local_day(current_time())
    load = load_of([person], actor, today)[0]

    return render_template(
        "workload/person.html",
        load=load,
        person=person,
        tasks=load.visible_tasks[:MAX_TASKS],
        more_tasks=max(len(load.visible_tasks) - MAX_TASKS, 0),
        away=away_people([person.id], today).get(person.id),
        tickets_url=url_for("tickets.list_tickets_page", tecnico=person.id, activos=1, vista="todos"),
        can_reassign=can_manage_assignments(actor),
        **_shared(),
    )


def _project():
    """El proyecto del que se pidió ver a sus personas, si quien mira puede verlo."""
    number = int_arg("proyecto")

    if number is None or not value_of(settings.PROJECTS_ENABLED):
        return None

    project = get_project(number)

    return project if project is not None and can_view_project(current_user, project) else None


def _shared() -> dict:
    return {
        "hours": short_hours,
        "room_limit": ROOM_LIMIT,
        "ticket_days": TICKET_DAYS,
        "hours_per_ticket": value_of(settings.WORKLOAD_HOURS_PER_TICKET),
        "projects_on": value_of(settings.PROJECTS_ENABLED),
    }
