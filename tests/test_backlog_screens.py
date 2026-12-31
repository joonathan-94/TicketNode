"""Las páginas del backlog y de los sprints: quién entra, qué muestran y qué guardan. Las reglas
están en `test_sprints.py` y lo que hace el JavaScript, en `test_browser_backlog.py`."""

import re
from datetime import timedelta

import pytest

from src.ticketnode.extensions import db
from src.ticketnode.formatting import local_day
from src.ticketnode.models import SprintState
from src.ticketnode.projects.service import set_archived
from src.ticketnode.projects.sprints import (
    active_sprint,
    create_sprint,
    get_sprint,
    start_sprint,
)
from src.ticketnode.sla.periods import current_time
from src.ticketnode.tasks.service import set_sprint
from tests import group_helpers, project_helpers
from tests.project_helpers import new_project, who
from tests.task_helpers import load_project, load_task, move, new_task
from tests.test_pages_smoke import QueryCounter
from tests.test_project_views import FETCH
from tests.ticket_helpers import login, plain_text, text

people = group_helpers.people
team = project_helpers.team


@pytest.fixture()
def data(app, team):
    """El proyecto Scrum de Diego (`tec`): «Uno» en el Sprint 1, activo; «Dos», en el Sprint 2, y
    «Tres» y «Cuatro» en el backlog. Valentina (`tec2`) tiene «Uno» y «Tres»."""
    with app.app_context():
        project = new_project(team, "tec", members=("tec2",), metodologia="SCRUM")
        tasks = [
            new_task(team, project, "Uno", to=("tec2",), estimacion="3"),
            new_task(team, project, "Dos"),
            new_task(team, project, "Tres", to=("tec2",)),
            new_task(team, project, "Cuatro"),
        ]
        today = local_day(current_time())
        sprints = [
            create_sprint(
                project,
                {
                    "nombre": f"Sprint {number}",
                    "fecha_inicio": str(today + timedelta(days=start)),
                    "fecha_fin": str(today + timedelta(days=start + 11)),
                    "capacidad": "2",
                },
                actor=who(team, "tec"),
            )
            for number, start in ((1, 0), (2, 14))
        ]

        for task, sprint in zip(tasks, sprints, strict=False):
            set_sprint(task, sprint.id, actor=who(team, "tec"))

        start_sprint(sprints[0], actor=who(team, "tec"))
        db.session.commit()

        return {
            "project": project.public_id,
            "url": f"/projects/{project.public_id}",
            "tasks": [task.public_id for task in tasks],
            "sprints": [sprint.id for sprint in sprints],
        }


def titles(page: str) -> list[str]:
    """Los de las filas, en el orden en que se ven."""
    return re.findall(r'data-open-task="\d+"[^>]*>([^<]+)</a>', page)


def sprint_of(number) -> str | None:
    task = load_task(number)

    return None if task.sprint is None else task.sprint.nombre


# --- Quién entra -----------------------------------------------------------------------------

READ = ("/backlog", "/sprints/1")
MANAGE = ("/sprints/new", "/sprints/1/edit", "/sprints/1/close", "/sprints/2/start", "/sprints/2/discard")


def test_who_sees_it_and_who_plans_it(client, team, data):
    expected = {"tec": (200, 200), "tec2": (200, 403), "sup": (404, 404), "req": (403, 403)}

    for key, (read, manage) in expected.items():
        login(client, team[key])

        for paths, status in ((READ, read), (MANAGE, manage)):
            for path in paths:
                response = client.get(data["url"] + path)
                # Con uno activo, iniciar el otro no se puede: lo dice y vuelve.
                wanted = 302 if (status, path) == (200, "/sprints/2/start") else status
                assert response.status_code == wanted, (key, path)

        client.post("/logout")


def test_a_member_sees_no_planning_and_cannot_send_it(client, app, team, data):
    login(client, team["tec2"])
    page = text(client.get(data["url"] + "/backlog"))

    for hidden in ("Nuevo sprint", "Cerrar sprint", "Iniciar sprint", "Subir", "draggable=\"true\""):
        assert hidden not in page, hidden

    # El sprint es un dato más de la tarea: cambia el de las suyas.
    assert page.count("Mover a otro sprint") == 2

    _one, two, three, four = data["tasks"]
    assert client.post(f"/tasks/{three}/backlog", data={"antes": two}).status_code == 403
    assert client.post(data["url"] + "/sprints/1/close", data={"destino": "0"}).status_code == 403
    client.post(f"/tasks/{three}/fields/sprint", data={"valor": data["sprints"][0]})
    client.post(f"/tasks/{four}/fields/sprint", data={"valor": data["sprints"][0]})

    with app.app_context():
        assert (sprint_of(three), sprint_of(four)) == ("Sprint 1", None)


def test_other_projects_have_no_backlog(client, app, team, data):
    with app.app_context():
        project = new_project(team, "tec", nombre="Clásico")
        url, task = f"/projects/{project.public_id}", new_task(team, project).public_id

    login(client, team["tec"])

    for path in (*READ, *MANAGE):
        assert client.get(url + path).status_code == 404, path

    assert client.get(data["url"] + "/sprints/9").status_code == 404
    assert client.get(f"/tasks/{task}/fields/sprint").status_code == 404
    assert client.post(f"/tasks/{task}/backlog", data={"sprint": ""}).status_code == 404

    for path in ("", "/list", "/table", f"/tasks/new?sprint={data['sprints'][0]}"):
        page = text(client.get(url + path))
        assert "/backlog" not in page and "Sprint" not in page, path


def test_a_finished_project_is_only_read(client, app, team, data):
    with app.app_context():
        project = load_project(data["project"])
        set_archived(project, True, actor=who(team, "tec"))
        db.session.commit()

    login(client, team["tec"])
    page = text(client.get(data["url"] + "/backlog"))

    assert titles(page) == ["Uno", "Dos", "Tres", "Cuatro"]
    assert "Nuevo sprint" not in page and "draggable=\"true\"" not in page
    assert client.post(f"/tasks/{data['tasks'][0]}/backlog", data={"sprint": ""}).status_code != 200

    with app.app_context():
        assert sprint_of(data["tasks"][0]) == "Sprint 1"


# --- Lo que muestra --------------------------------------------------------------------------


def test_the_page_tells_the_load_of_each_sprint(client, team, data):
    login(client, team["tec"])
    page = plain_text(client.get(data["url"] + "/backlog"))

    assert "0 de 3 puntos 0 de 1 tarea Capacidad: 2, 1 de más" in page
    assert "0 puntos 1 tarea Capacidad: 2 1 sin estimar" in page
    assert "2 tareas, lo más importante primero" in page


def test_the_filters_apply_to_every_section(client, app, team, data):
    login(client, team["tec"])

    with app.app_context():
        person = who(team, "tec2").id

    assert titles(text(client.get(data["url"] + "/backlog?q=tre"))) == ["Tres"]
    page = text(client.get(f"{data['url']}/backlog?responsable={person}"))
    assert titles(page) == ["Uno", "Tres"]
    # La carga del sprint es la suya, no la de lo que se filtró.
    assert "Ninguna coincide con los filtros." in page


def test_what_is_done_stays_in_its_sprint_and_leaves_the_backlog(client, app, team, data):
    with app.app_context():
        move(team, load_task(data["tasks"][0]))
        move(team, load_task(data["tasks"][3]))

    login(client, team["tec"])
    assert titles(text(client.get(data["url"] + "/backlog"))) == ["Uno", "Dos", "Tres"]


def test_the_backlog_shows_the_first_ones_and_offers_the_rest(client, team, data, monkeypatch):
    monkeypatch.setattr("src.ticketnode.tasks.backlog.BACKLOG_SHOWN", 1)
    login(client, team["tec"])
    page = text(client.get(data["url"] + "/backlog"))

    assert "primeras 1 de 2 tareas" in page
    assert titles(page) == ["Uno", "Dos", "Tres"]
    # La última que se ve también se puede bajar.
    assert f"Bajar {load_code(page, 'Tres')}" in page
    assert titles(text(client.get(data["url"] + "/backlog?todas=1")))[-1] == "Cuatro"


def load_code(page: str, title: str) -> str:
    return re.search(r"(T-\d+)</span>\s*<a[^>]*>" + title, page)[1]


def test_the_page_costs_the_same_with_more_tasks(client, app, team, data):
    login(client, team["tec"])
    client.get(data["url"] + "/backlog")

    with app.app_context(), QueryCounter() as before:
        client.get(data["url"] + "/backlog")

    with app.app_context():
        project = load_project(data["project"])

        for number in range(12):
            new_task(team, project, f"Otra {number}", to=("tec2",))

    with app.app_context(), QueryCounter() as after:
        client.get(data["url"] + "/backlog")

    assert after.count <= before.count <= 40


# --- Las vistas ------------------------------------------------------------------------------


@pytest.mark.parametrize("view", ["list", "board", "table", "gantt"])
def test_the_views_filter_by_sprint(client, team, data, view):
    login(client, team["tec"])

    for value, wanted in (
        ("activo", {"Uno"}),
        (str(data["sprints"][1]), {"Dos"}),
        ("sin", {"Tres", "Cuatro"}),
        ("loquesea", {"Uno", "Dos", "Tres", "Cuatro"}),
    ):
        page = text(client.get(f"{data['url']}/{view}?sprint={value}"))
        shown = {t for t in ("Uno", "Dos", "Tres", "Cuatro") if f">{t}<" in page}
        assert shown == wanted, value


def test_the_table_groups_and_orders_by_sprint(client, team, data):
    login(client, team["tec"])
    page = plain_text(client.get(data["url"] + "/table?agrupar=sprint&col=sprint"))
    places = [page.index(name) for name in ("Uno", "Dos", "Tres")]

    assert places == sorted(places)
    assert client.get(data["url"] + "/table?orden=sprint&col=sprint").status_code == 200


# --- Lo que guarda ---------------------------------------------------------------------------


def test_ordering_and_moving_from_the_page(client, app, team, data):
    login(client, team["tec"])
    one, _two, three, four = data["tasks"]
    here = data["url"] + "/backlog?q=x"

    # «Subir»: no dice sprint, así que sigue en el suyo.
    response = client.post(f"/tasks/{four}/backlog", data={"antes": three, "volver": here})
    assert response.location.endswith(here)
    assert titles(text(client.get(data["url"] + "/backlog"))) == ["Uno", "Dos", "Cuatro", "Tres"]

    client.post(f"/tasks/{four}/backlog", data={"sprint": data["sprints"][0], "despues": one})
    page = text(client.get(data["url"] + "/backlog"))
    assert titles(page) == ["Uno", "Cuatro", "Dos", "Tres"]
    assert "pasó a «Sprint 1»" in page

    client.post(f"/tasks/{four}/undo", data=undo_data(page))
    assert titles(text(client.get(data["url"] + "/backlog"))) == ["Uno", "Dos", "Cuatro", "Tres"]


def undo_data(page: str) -> dict[str, str]:
    form = re.search(r"<form[^>]*/undo.*?</form>", page, re.DOTALL)[0]

    return dict(re.findall(r'name="([^"]+)" value="([^"]*)"', form))


@pytest.mark.parametrize("junk", [{"sprint": "x"}, {"sprint": "9" * 30}, {"antes": "x"}, {}])
def test_junk_moves_nothing(client, app, team, data, junk):
    login(client, team["tec"])
    response = client.post(f"/tasks/{data['tasks'][0]}/backlog", data=junk)

    assert response.status_code in (302, 400)
    with app.app_context():
        assert sprint_of(data["tasks"][0]) == "Sprint 1"


def test_creating_a_sprint_and_a_task_in_it(client, app, team, data):
    login(client, team["tec"])
    form = text(client.get(data["url"] + "/sprints/new"))
    assert 'value="Sprint 3"' in form

    wrong = client.post(data["url"] + "/sprints/new", data={"nombre": "", "fecha_inicio": "x"})
    assert wrong.status_code == 200 and "is-invalid" in text(wrong)

    client.post(data["url"] + "/sprints/new", data={"nombre": "Último", "objetivo": "Cerrar"})

    with app.app_context():
        sprint = get_sprint(load_project(data["project"]), 3)
        assert (sprint.nombre, sprint.objetivo) == ("Último", "Cerrar")
        number = sprint.id

    client.post(data["url"] + "/tasks/new", data={"titulo": "Nueva", "sprint": number})
    page = text(client.get(data["url"] + "/backlog"))
    assert titles(page) == ["Uno", "Dos", "Nueva", "Tres", "Cuatro"]


def test_starting_warns_and_closing_carries_the_pending_ones(client, app, team, data):
    login(client, team["tec"])
    page = plain_text(client.get(data["url"] + "/sprints/1/close"))
    assert "Terminado: 0 de una tarea, 0 de 3 puntos" in page and "Uno" in page

    # Sin elegir a dónde, no se cierra.
    client.post(data["url"] + "/sprints/1/close", data={})

    with app.app_context():
        assert active_sprint(load_project(data["project"])).numero == 1

    done = client.post(
        data["url"] + "/sprints/1/close",
        data={"destino": data["sprints"][1]},
        follow_redirects=True,
    )
    assert "Una tarea pasó a «Sprint 2»" in plain_text(done)

    page = plain_text(client.get(data["url"] + "/sprints/2/start"))
    assert "Supera la capacidad del equipo en 1 punto (" in page
    assert "Una tarea sin estimar" in page
    client.post(data["url"] + "/sprints/2/start")

    closed = plain_text(client.get(data["url"] + "/sprints/1"))
    assert "Se comprometieron 3 puntos Se terminaron 0" in closed
    assert "Quedaron sin terminar (1)" in closed

    with app.app_context():
        assert active_sprint(load_project(data["project"])).numero == 2


def test_what_cannot_be_done_says_so_and_returns(client, app, team, data):
    login(client, team["tec"])

    for path, message in (
        ("/sprints/2/start", "Primero hay que cerrar Sprint 1"),
        ("/sprints/2/close", "no está activo"),
        ("/sprints/1/discard", "ya empezó"),
    ):
        page = client.get(data["url"] + path, follow_redirects=True)
        assert message in plain_text(page), path
        client.post(data["url"] + path, data={"destino": "0"})

    client.post(data["url"] + "/sprints/2/discard")
    page = client.get(data["url"] + "/sprints/2/edit", follow_redirects=True)
    assert "ya terminó: no se puede cambiar" in plain_text(page)

    with app.app_context():
        project = load_project(data["project"])
        assert [get_sprint(project, n).estado for n in (1, 2)] == [
            SprintState.ACTIVO,
            SprintState.DESCARTADO,
        ]
        assert sprint_of(data["tasks"][1]) is None


def test_the_task_tells_and_changes_its_sprint(client, app, team, data):
    login(client, team["tec"])
    number = data["tasks"][2]
    editor = text(client.get(f"/tasks/{number}/fields/sprint"))
    assert "Sprint 1" in editor and "Backlog" in editor

    client.post(f"/tasks/{number}/fields/sprint", data={"valor": data["sprints"][1]})
    assert "Sprint 2" in plain_text(client.get(f"/tasks/{number}"))
    assert "Sprint 2" in plain_text(client.get(f"/tasks/{number}/panel", headers=FETCH))

    chosen = {"tarea": [f"{n}-{version}" for n, version in versions(app, data["tasks"])]}
    page = client.get(data["url"] + "/tasks/bulk/sprint", query_string=chosen)
    assert page.status_code == 200 and "Sprint 1" in text(page)


def versions(app, numbers) -> list[tuple[int, int]]:
    with app.app_context():
        return [(number, load_task(number).version) for number in numbers]
