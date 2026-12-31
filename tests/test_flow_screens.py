"""La página «Flujo» y la antigüedad de cada tarjeta en el tablero (docs/11, 41.1 octies)."""

import json
import re
from datetime import timedelta
from html import unescape

import pytest
from sqlalchemy import update

from src.ticketnode.extensions import db
from src.ticketnode.models import ProjectHistory, TaskCategory
from tests import group_helpers, project_helpers
from tests.project_helpers import new_project
from tests.task_helpers import load_project, move, new_task
from tests.test_pages_smoke import QueryCounter
from tests.ticket_helpers import login, plain_text, text

people = group_helpers.people
team = project_helpers.team


@pytest.fixture()
def url(app, team):
    """Un proyecto Kanban de Diego (`tec`) con Valentina (`tec2`): una tarea por empezar, una en
    curso desde hace dos semanas y una hecha."""
    with app.app_context():
        project = new_project(team, "tec", members=("tec2",), metodologia="KANBAN")
        new_task(team, project, "Esperando")
        running = new_task(team, project, "Haciendo", to=("tec2",))
        move(team, running, TaskCategory.EN_CURSO)
        done = new_task(team, project, "Lista")
        move(team, done, TaskCategory.EN_CURSO)
        db.session.execute(
            update(ProjectHistory).values(fecha_hora=ProjectHistory.fecha_hora - timedelta(days=14))
        )
        db.session.commit()
        move(team, done, TaskCategory.HECHA)

        return f"/projects/{project.public_id}"


def test_whoever_sees_the_project_sees_its_flow(client, team, url):
    for key, status in {"tec": 200, "tec2": 200, "sup": 404, "req": 403}.items():
        login(client, team[key])
        assert client.get(url + "/flow").status_code == status, key
        client.post("/logout")


@pytest.mark.parametrize("method", ["CLASICO", "PERSONAL"])
def test_other_ways_of_working_do_not_have_it(client, app, team, method):
    with app.app_context():
        url = f"/projects/{new_project(team, 'tec', metodologia=method).public_id}"

    login(client, team["tec"])
    assert client.get(url + "/flow").status_code == 404
    assert "/flow" not in text(client.get(url))


def test_a_kanban_project_opens_it_from_its_tab_and_a_scrum_one_from_the_metrics(
    client, app, team, url
):
    login(client, team["tec"])
    assert re.search(r'href="[^"]+/flow"\s+aria-current="page"', text(client.get(url + "/flow")))
    assert client.get(url + "/metrics").status_code == 404

    with app.app_context():
        scrum = f"/projects/{new_project(team, 'tec', metodologia='SCRUM').public_id}"

    page = text(client.get(scrum + "/metrics"))
    assert f'href="{scrum}/flow"' in page
    assert f'href="{scrum}/metrics" aria-current="page"' in text(client.get(scrum + "/flow"))


def test_without_tasks_it_says_what_will_appear(client, app, team):
    with app.app_context():
        url = f"/projects/{new_project(team, 'tec', metodologia='KANBAN').public_id}"

    login(client, team["tec"])
    page = plain_text(client.get(url + "/flow"))
    assert "Todavía no hay nada que medir" in page
    assert "Tiempo de ciclo" not in page


def test_it_tells_the_times_the_stages_and_the_oldest(client, team, url):
    login(client, team["tec"])
    response = client.get(url + "/flow")
    page = plain_text(response)

    assert "Terminadas 1 tarea" in page
    assert "En curso 1 tarea" in page
    assert "Por empezar: 1 En curso: 1 Hechas en el período: 1" in page
    assert re.search(r"Haciendo En curso \d+ días", page)
    stages, cycle = (
        json.loads(unescape(found))
        for found in re.findall(r'data-points="([^"]+)"', text(response))
    )
    assert [row["value"] for row in stages[-1]["rows"]] == ["1", "1", "1"]
    assert sum(int(point["rows"][0]["value"]) for point in cycle) == 1


@pytest.mark.parametrize(
    ("query", "chosen"),
    [("", 90), ("?periodo=30", 30), ("?periodo=180", 180), ("?periodo=7", 90), ("?periodo=x", 90)],
)
def test_the_period_is_one_of_the_offered(client, team, url, query, chosen):
    login(client, team["tec"])
    page = text(client.get(url + "/flow" + query))

    assert re.search(rf'periodo={chosen}" aria-current="page"', page)
    assert len(re.findall(r'periodo=\d+" aria-current', page)) == 1


def test_no_name_of_a_person_is_in_the_flow(client, app, team, url):
    login(client, team["sup"])

    with app.app_context():
        names = [
            m.usuario.apellido
            for m in load_project(int(url.rsplit("/", 1)[1])).miembros_vigentes
        ]

    client.post("/logout")
    login(client, team["tec"])
    page = text(client.get(url + "/flow"))
    content = page[page.index('class="backlog"') : page.index("TicketNode no mide a cada persona")]
    assert names and not any(name in content for name in names)


def test_the_board_tells_how_long_a_card_has_been_in_its_column(client, team, url):
    login(client, team["tec"])
    page = text(client.get(url + "/board"))

    assert len(re.findall(r"Lleva \d+ días laborales en esta columna", page)) == 1


def test_the_number_of_queries_does_not_depend_on_the_tasks(client, app, team, url):
    login(client, team["tec"])
    spent = {}

    for path in ("/flow", "/board"):
        client.get(url + path)

        with app.app_context(), QueryCounter() as counter:
            client.get(url + path)

        spent[path] = counter.count

    with app.app_context():
        project = load_project(int(url.rsplit("/", 1)[1]))

        for number in range(6):
            task = new_task(team, project, f"Más {number}")
            move(team, task, TaskCategory.EN_CURSO)

    for path, before in spent.items():
        with app.app_context(), QueryCounter() as counter:
            client.get(url + path)

        assert counter.count <= before, path
