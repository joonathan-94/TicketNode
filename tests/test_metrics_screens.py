"""La página de un sprint y la de «Métricas» (docs/11, 41.1 sexies)."""

import json
import re
from html import unescape

import pytest

from src.ticketnode.extensions import db
from src.ticketnode.models import TaskCategory
from src.ticketnode.projects.sprints import close_sprint
from tests import group_helpers, project_helpers, test_backlog_screens
from tests.project_helpers import new_project, who
from tests.task_helpers import load_project, load_task, move
from tests.test_pages_smoke import QueryCounter
from tests.ticket_helpers import login, plain_text, text

people = group_helpers.people
team = project_helpers.team
data = test_backlog_screens.data


def finish_first(app, team, data) -> None:
    """Termina «Uno», de 3 puntos, y cierra el Sprint 1."""
    with app.app_context():
        task = load_task(data["tasks"][0])
        move(team, task, TaskCategory.HECHA)
        sprint = task.sprint
        close_sprint(sprint, 0, actor=who(team, "tec"))
        db.session.commit()


def points(page: str) -> list:
    return [json.loads(unescape(found)) for found in re.findall(r'data-points="([^"]+)"', page)]


def test_whoever_sees_the_project_sees_its_metrics(client, team, data):
    for key, status in {"tec": 200, "tec2": 200, "sup": 404, "req": 403}.items():
        login(client, team[key])
        assert client.get(data["url"] + "/metrics").status_code == status, key
        client.post("/logout")


def test_only_scrum_projects_have_them(client, app, team):
    with app.app_context():
        url = f"/projects/{new_project(team, 'tec').public_id}"

    login(client, team["tec"])
    assert client.get(url + "/metrics").status_code == 404
    assert "/metrics" not in text(client.get(url))


def test_before_the_first_sprint_it_says_what_will_appear(client, app, team):
    with app.app_context():
        url = f"/projects/{new_project(team, 'tec', metodologia='SCRUM').public_id}"

    login(client, team["tec"])
    page = plain_text(client.get(url + "/metrics"))
    assert "Todavía no hay nada que medir" in page
    assert "Velocidad del equipo" not in page


def test_the_running_sprint_is_drawn_with_its_table(client, team, data):
    login(client, team["tec"])

    for path in ("/sprints/1", "/metrics"):
        page = client.get(data["url"] + path)
        first, second = points(text(page))
        assert first[-1]["rows"][0]["value"] == "3"
        assert [row["name"] for row in second[-1]["rows"]] == ["Terminado", "Total"]
        words = plain_text(page)
        assert "Va al día: faltan 3 puntos." in words
        assert "Ver el avance como tabla" in words

    # Uno planificado todavía no tiene avance.
    assert "data-sprint-chart" not in text(client.get(data["url"] + "/sprints/2"))


def test_closing_one_gives_the_velocity_everywhere(client, app, team, data):
    login(client, team["tec"])
    assert "por sprint" not in plain_text(client.get(data["url"] + "/backlog"))
    finish_first(app, team, data)
    page = plain_text(client.get(data["url"] + "/metrics"))

    assert "Velocidad 3 puntos por sprint, según el último" in page
    assert "Terminado de lo comprometido 100 % en el último sprint" in page
    assert "Lo que queda por hacer 0 puntos en todo el proyecto; 3 tareas sin estimar no cuentan" in page
    assert "El equipo termina unos 3 puntos por sprint" in plain_text(client.get(data["url"] + "/backlog"))
    assert "El equipo termina unos 3 por sprint" in plain_text(client.get(data["url"] + "/sprints/new"))
    assert "Terminado: 3 Total: 3" in plain_text(client.get(data["url"] + "/sprints/1"))


def test_what_came_later_is_listed_with_its_task(client, app, team, data):
    login(client, team["tec"])
    client.post(
        f"/tasks/{data['tasks'][2]}/fields/sprint", data={"valor": data["sprints"][0]}
    )
    page = plain_text(client.get(data["url"] + "/sprints/1"))
    assert "Cambios después de iniciar (1)" in page
    assert re.search(r"Tres Entró el \d\d-\d\d-\d{4} Sin estimar", page)

    with app.app_context():
        version = load_task(data["tasks"][2]).version

    client.post(
        f"/tasks/{data['tasks'][2]}/fields/estimate", data={"estimacion": "5", "version": version}
    )
    page = plain_text(client.get(data["url"] + "/sprints/1"))
    assert "Cambios después de iniciar (1)" in page
    assert "+5 puntos" in page


def test_no_name_of_a_person_is_in_the_metrics(client, app, team, data):
    finish_first(app, team, data)
    login(client, team["sup"])

    with app.app_context():
        project = load_project(data["project"])
        names = [m.usuario.apellido for m in project.miembros_vigentes]

    client.post("/logout")
    login(client, team["tec"])
    page = text(client.get(data["url"] + "/metrics"))
    main = page[page.index('class="backlog"') :]
    assert names and not [name for name in names if name in main]


@pytest.mark.parametrize("path", ["/metrics", "/sprints/1"])
def test_the_page_costs_the_same_with_more_tasks(client, app, team, data, path):
    from src.ticketnode.tasks.service import create_task, set_sprint

    login(client, team["tec"])
    client.get(data["url"] + path)

    def count() -> int:
        with app.app_context(), QueryCounter() as counter:
            assert client.get(data["url"] + path).status_code == 200

        return counter.count

    before = count()

    with app.app_context():
        project = load_project(data["project"])

        for number in range(10):
            task = create_task(
                project, {"titulo": f"Más {number}", "estimacion": "1"}, actor=who(team, "tec")
            )
            set_sprint(task, data["sprints"][0], actor=who(team, "tec"))

        db.session.commit()

    assert count() == before
