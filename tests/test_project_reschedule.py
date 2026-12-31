"""El calendario laboral cambia y unas tareas quedan en un día no laboral: el proyecto avisa y las
reprograma con la vista previa (docs/06, RN-207). El cálculo está en `test_schedule.py`."""

import re
from datetime import date

import pytest

from src.ticketnode.extensions import db
from src.ticketnode.models import TaskCategory
from src.ticketnode.projects.service import set_archived
from src.ticketnode.sla import work_calendar
from src.ticketnode.tasks.dependency_changes import add_dependency
from src.ticketnode.worktime import WorkCalendar
from tests import group_helpers, project_helpers
from tests.project_helpers import new_project, who
from tests.task_helpers import load_project, load_task, move, new_task, update
from tests.test_task_scheduling import dated, press, seen
from tests.ticket_helpers import login, text

people = group_helpers.people
team = project_helpers.team


@pytest.fixture()
def holiday(monkeypatch):
    """Agrega un feriado de noviembre de 2026 al calendario."""

    def add(day):
        monkeypatch.setattr(
            work_calendar, "DEMO_CALENDAR", WorkCalendar(feriados=(date(2026, 11, day),))
        )

    monkeypatch.setattr(work_calendar, "DEMO_CALENDAR", WorkCalendar())

    return add


class Plan:
    """Medir (2 al 4) → Cablear (5 al 6), y Pintar (9 al 10) por su cuenta."""

    def __init__(self, team):
        project = new_project(team, "tec", members=("tec2",))
        survey = dated(team, project, "Medir", 2, 4)
        cables = dated(team, project, "Cablear", 5, 6)
        paint = dated(team, project, "Pintar", 9, 10)
        add_dependency(cables, survey, "FI", "0", actor=who(team, "tec"))
        db.session.commit()
        self.project = project.public_id
        self.survey, self.cables, self.paint = (
            task.public_id for task in (survey, cables, paint)
        )


@pytest.fixture()
def plan(app, team, holiday):
    with app.app_context():
        return Plan(team)


@pytest.fixture()
def dates(app):
    def read(number):
        with app.app_context():
            task = load_task(number)

            return task.fecha_inicio.day, task.fecha_fin.day

    return read


def pages(plan) -> list[str]:
    return [f"/projects/{plan.project}", f"/projects/{plan.project}/gantt"]


def test_nothing_is_told_while_everything_is_on_workdays(client, team, plan):
    login(client, team["tec"])

    for page in pages(plan):
        assert "en un día no laboral" not in client.get(page).text


def test_a_new_holiday_moves_nothing_but_is_told(client, team, plan, holiday, dates):
    holiday(4)
    login(client, team["tec"])

    for page in pages(plan):
        found = text(client.get(page))

        assert f"Una tarea empieza o termina en un día no laboral: T-{plan.survey} ." in seen(found)
        assert "/reschedule" in found

    assert dates(plan.survey) == (2, 4)


def test_it_is_reprogrammed_with_the_preview_and_undone(client, app, team, plan, holiday, dates):
    holiday(4)
    login(client, team["tec"])
    back = f"/projects/{plan.project}/gantt"
    page = text(client.get(f"/projects/{plan.project}/reschedule", query_string={"volver": back}))
    told = seen(page)

    assert "Se mueven 2 tareas" in told
    assert re.search(r"Medir 02-11-2026 a 04-11-2026 pasa a 02-11-2026 a 05-11-2026", told)
    assert re.search(r"Cablear 05-11-2026 a 06-11-2026 pasa a 06-11-2026 a 09-11-2026", told)
    assert (dates(plan.survey), dates(plan.cables)) == ((2, 4), (5, 6))

    page = press(client, page)

    assert "Se movieron 2 tareas." in page
    assert "en un día no laboral" not in page
    assert (dates(plan.survey), dates(plan.cables)) == ((2, 5), (6, 9))
    assert dates(plan.paint) == (9, 10)

    # El historial de cada una dice por qué se movió.
    assert "Se movió con: un cambio del calendario laboral" in text(
        client.get(f"/tasks/{plan.cables}")
    )

    page = press(client, page, "Deshacer")

    assert "Las tareas volvieron a sus fechas." in page
    assert (dates(plan.survey), dates(plan.cables)) == ((2, 4), (5, 6))


def test_if_something_changed_the_preview_is_shown_again(client, app, team, plan, holiday, dates):
    holiday(4)
    login(client, team["tec"])
    page = text(client.get(f"/projects/{plan.project}/reschedule"))

    with app.app_context():
        update(team, load_task(plan.survey), fecha_inicio="2026-11-03")

    page = press(client, page)

    assert "Alguien cambió el proyecto mientras mirabas esta vista previa." in page
    assert dates(plan.survey) == (3, 4)

    press(client, page)

    assert dates(plan.survey) == (3, 5)


def test_a_made_up_confirmation_moves_nothing(client, team, plan, holiday, dates):
    holiday(4)
    login(client, team["tec"])
    page = client.post(f"/projects/{plan.project}/reschedule", data={"mover": "x"})

    assert "Se mueven 2 tareas" in seen(text(page))
    assert dates(plan.survey) == (2, 4)


def test_with_nothing_to_move_it_says_so(client, team, plan):
    login(client, team["tec"])
    page = text(client.get(f"/projects/{plan.project}/reschedule", follow_redirects=True))

    assert "Ya no queda ninguna tarea por reprogramar." in page


def test_what_does_not_move_alone_is_named(client, app, team, plan, holiday, dates):
    holiday(10)

    with app.app_context():
        update(team, load_task(plan.cables), fecha_inicio="2026-11-09", fecha_fin="2026-11-10")
        move(team, load_task(plan.paint), TaskCategory.EN_CURSO)

    login(client, team["tec"])
    told = seen(text(client.get(f"/projects/{plan.project}/reschedule")))

    assert "Se mueve 1 tarea" in told
    assert (
        f"T-{plan.paint} Pintar queda en un día no laboral: ya está en curso y no se mueve sola."
        in told
    )


def test_when_none_moves_alone_there_is_no_button(client, app, team, plan, holiday):
    holiday(10)

    with app.app_context():
        update(team, load_task(plan.paint), fecha_fija=True)

    login(client, team["tec"])
    page = text(client.get(f"/projects/{plan.project}"))

    assert "Tiene fecha fija o ya empezó: cambia sus fechas a mano." in seen(page)
    assert "/reschedule" not in page


def test_a_member_is_told_but_has_no_button(client, team, plan, holiday):
    holiday(4)
    login(client, team["tec2"])
    page = text(client.get(f"/projects/{plan.project}/gantt"))

    assert "en un día no laboral" in page
    assert "/reschedule" not in page


def test_a_read_only_project_tells_nothing(client, app, team, plan, holiday, dates):
    holiday(4)

    with app.app_context():
        set_archived(load_project(plan.project), True, actor=who(team, "tec"))
        db.session.commit()

    login(client, team["tec"])

    assert "en un día no laboral" not in text(client.get(f"/projects/{plan.project}/gantt"))

    client.post(f"/projects/{plan.project}/reschedule")

    assert dates(plan.survey) == (2, 4)


def test_many_are_summed_up(client, app, team, plan, holiday):
    with app.app_context():
        for number in range(6):
            new_task(
                team,
                load_project(plan.project),
                f"Otra {number}",
                fecha_inicio="2026-11-04",
                fecha_fin="2026-11-04",
            )

    holiday(4)
    login(client, team["tec"])
    told = seen(text(client.get(f"/projects/{plan.project}")))

    assert "7 tareas empiezan o terminan en un día no laboral:" in told
    assert re.search(r"(T-\d+ ,? ?){4}y 3 más\.", told)
