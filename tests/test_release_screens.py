"""Las páginas de las versiones, de los errores escalados y de «Escalar a desarrollo»: quién entra,
qué muestran y qué guardan. Las reglas están en `test_releases.py` y `test_triage.py`."""

import re

import pytest

from src.ticketnode.extensions import db
from src.ticketnode.models import Tarea
from src.ticketnode.projects.releases import (
    create_release,
    get_release,
    publish_release,
)
from src.ticketnode.projects.service import set_receives_errors
from src.ticketnode.tasks.links import link_ticket
from src.ticketnode.tasks.service import set_release
from src.ticketnode.tasks.triage import pending_reports, report_error, reviewed_reports
from tests import group_helpers, project_helpers
from tests.project_helpers import new_project, who
from tests.task_helpers import load_project, load_task, move, new_task
from tests.test_pages_smoke import QueryCounter
from tests.test_project_views import FETCH
from tests.ticket_helpers import (
    login,
    make_ticket,
    plain_text,
    text,
    ticket_by_public_id,
)

people = group_helpers.people
team = project_helpers.team


@pytest.fixture()
def data(app, team, catalog):
    """El proyecto Scrum de Diego (`tec`), con Valentina (`tec2`): la versión 1.0 lleva «Hecha» y
    «Falta»; la 1.1 está vacía. Espera un error del ticket."""
    ticket = make_ticket(app, catalog, team["req"]["id"], title="Se cierra al guardar")

    with app.app_context():
        actor = who(team, "tec")
        project = new_project(team, "tec", members=("tec2",), metodologia="SCRUM", nombre="Portal")
        set_receives_errors(project, True, actor=actor)
        first, second = (create_release(project, {"nombre": n}, actor=actor) for n in ("1.0", "1.1"))
        done, left = new_task(team, project, "Hecha"), new_task(team, project, "Falta")
        move(team, done)

        for task in (done, left):
            set_release(task, first.id, actor=actor)

        report = report_error(
            ticket_by_public_id(ticket), project.id, {"titulo": "Se cierra"}, actor=who(team, "sup2")
        )
        db.session.commit()

        return {
            "url": f"/projects/{project.public_id}",
            "project": project.public_id,
            "ticket": ticket,
            "report": report.id,
            "releases": [first.id, second.id],
            "tasks": [done.public_id, left.public_id],
        }


def release(data, number=1):
    return get_release(load_project(data["project"]), number)


# --- Quién entra -----------------------------------------------------------------------------

READ = ("/releases", "/releases/1", "/releases/1/notes/download", "/triage")
MANAGE = (
    "/releases/new",
    "/releases/1/edit",
    "/releases/1/notes",
    "/releases/1/notes/reset",
    "/releases/1/publish",
    "/releases/1/discard",
)


@pytest.mark.parametrize(
    ("key", "read", "manage", "review"),
    [
        ("tec", 200, 200, 200),
        ("tec2", 200, 403, 200),
        ("admin", 200, 200, 200),
        ("sup2", 404, 404, 404),
        ("req", 403, 403, 403),
    ],
)
def test_who_sees_the_releases_and_who_manages_them(client, team, data, key, read, manage, review):
    login(client, team[key])
    pages = [(path, read) for path in READ] + [(path, manage) for path in MANAGE]
    pages += [(f"/triage/{data['report']}/{action}", review) for action in ("accept", "join", "reject")]

    for path, expected in pages:
        assert client.get(data["url"] + path).status_code == expected, path


@pytest.mark.parametrize("path", ["/releases/99", "/releases/99/publish", "/triage/99/accept"])
def test_what_does_not_exist_is_a_404(client, team, data, path):
    login(client, team["tec"])

    assert client.get(data["url"] + path).status_code == 404


def test_a_classic_project_has_neither_page_nor_tab(client, app, team):
    with app.app_context():
        number = new_project(team, "tec").public_id

    login(client, team["tec"])

    for path in (*READ, *MANAGE):
        assert client.get(f"/projects/{number}{path}").status_code == 404

    page = text(client.get(f"/projects/{number}/settings"))
    assert "/releases" not in page and "Errores desde los tickets" not in page


# --- Versiones -------------------------------------------------------------------------------


def test_a_release_is_created_edited_and_discarded(client, app, team, data):
    login(client, team["tec"])
    form = {"nombre": "2.0", "descripcion": "Lo grande", "fecha_prevista": "2027-01-15"}
    page = text(client.post(data["url"] + "/releases/new", data=form, follow_redirects=True))
    assert "La versión 2.0 fue creada." in page and "15-01-2027" in page

    again = client.post(data["url"] + "/releases/new", data=form)
    assert "ya tiene una versión con ese nombre" in text(again)

    page = text(
        client.post(
            data["url"] + "/releases/3/edit",
            data=form | {"nombre": "3.0", "version": "1"},
            follow_redirects=True,
        )
    )
    assert "La versión 3.0 fue actualizada." in page

    client.post(data["url"] + "/releases/3/discard")
    assert ">3.0</a>" not in text(client.get(data["url"] + "/releases"))


def test_the_page_tells_how_much_is_left_and_the_notes(client, team, data):
    login(client, team["tec2"])
    page = plain_text(client.get(data["url"] + "/releases/1"))

    assert "Tareas (2)" in page and "Otros cambios" in page and "Hecha (T-" in page
    assert "Corregir" not in page and "Descargar" in page


def test_publishing_asks_where_the_rest_goes_and_freezes_the_notes(client, app, team, data):
    login(client, team["tec"])
    question = text(client.get(data["url"] + "/releases/1/publish"))
    assert "Falta" in question and "Sin versión" in question and "1.1" in question

    page = plain_text(
        client.post(
            data["url"] + "/releases/1/publish",
            data={"destino": str(data["releases"][1])},
            follow_redirects=True,
        )
    )
    assert "La versión 1.0 fue publicada." in page

    with app.app_context():
        assert load_task(data["tasks"][1]).version_proyecto.nombre == "1.1"
        assert "Hecha" in release(data).notas

    # Ya no se edita, ni se corrige, ni se vuelve a publicar.
    for path in ("/edit", "/notes", "/publish", "/discard"):
        assert client.get(data["url"] + "/releases/1" + path).status_code == 302


def test_an_empty_release_explains_why_it_is_not_published(client, team, data):
    login(client, team["tec"])
    page = text(client.get(data["url"] + "/releases/2/publish", follow_redirects=True))

    assert "no tiene tareas hechas" in page


def test_the_notes_are_corrected_escaped_and_downloaded(client, app, team, data):
    login(client, team["tec"])
    url = data["url"] + "/releases/1/notes"
    assert "## Otros cambios" in client.get(url).get_data(as_text=True)

    notes = "## Novedades\r\n- <script>alert(1)</script>"
    page = client.post(url, data={"notas": notes, "version": "1"}, follow_redirects=True)
    body = page.get_data(as_text=True)
    assert "&lt;script&gt;alert(1)" in body and "<script>alert(1)" not in body

    late = client.post(url, data={"notas": "Otra", "version": "1"}, follow_redirects=True)
    assert "Otra persona cambió esta versión" in text(late)

    file = client.get(url + "/download")
    assert file.mimetype == "text/markdown"
    assert re.search(r'filename="notas-P-\d+-1\.0\.md"', file.headers["Content-Disposition"])
    assert file.get_data(as_text=True).startswith("# Portal 1.0\n")

    client.post(url + "/reset")
    with app.app_context():
        assert release(data).notas is None


@pytest.mark.parametrize("name", ['"; x="', "año/2\\..", "¡¿…"])
def test_the_file_name_is_always_safe(client, app, team, data, name):
    with app.app_context():
        create_release(load_project(data["project"]), {"nombre": name}, actor=who(team, "tec"))
        db.session.commit()

    login(client, team["tec"])
    header = client.get(data["url"] + "/releases/3/notes/download").headers["Content-Disposition"]

    assert re.fullmatch(r'attachment; filename="notas-P-\d+-[A-Za-z0-9._-]+\.md"', header)


# --- La versión en las vistas ----------------------------------------------------------------


def test_the_views_filter_and_group_by_release(client, team, data):
    login(client, team["tec"])
    url = data["url"] + "/list"

    assert "Falta" in text(client.get(f"{url}?version={data['releases'][0]}"))
    assert "Falta" not in plain_text(client.get(f"{url}?version={data['releases'][1]}"))
    grouped = plain_text(client.get(data["url"] + "/table?agrupar=version"))
    assert "1.0 2 tareas" in grouped
    # Una versión inventada no rompe la página.
    assert client.get(f"{url}?version=zz").status_code == 200


def test_the_release_is_changed_from_the_task(client, app, team, data):
    login(client, team["tec"])
    task = data["tasks"][1]
    assert "1.0" in plain_text(client.get(f"/tasks/{task}"))

    with app.app_context():
        version = load_task(task).version

    answer = client.post(
        f"/tasks/{task}/fields/release",
        data={"valor": str(data["releases"][1]), "version": str(version)},
        headers=FETCH,
    )
    assert answer.status_code == 200

    with app.app_context():
        assert load_task(task).version_proyecto.nombre == "1.1"


def test_many_tasks_change_their_release_from_the_list(client, app, team, data):
    login(client, team["tec"])

    with app.app_context():
        chosen = [f"{n}-{load_task(n).version}" for n in data["tasks"]]

    client.post(
        data["url"] + "/tasks/bulk/release",
        data={"tarea": chosen, "valor": str(data["releases"][1])},
    )

    with app.app_context():
        assert {load_task(n).version_proyecto.nombre for n in data["tasks"]} == {"1.1"}


# --- Errores escalados -----------------------------------------------------------------------


def test_the_project_announces_what_waits_and_the_team_accepts_it(client, app, team, data):
    login(client, team["tec2"])
    assert "Hay un error escalado desde los tickets" in text(client.get(data["url"]))
    assert "Se cierra" in text(client.get(data["url"] + "/triage"))

    page = text(
        client.post(
            f"{data['url']}/triage/{data['report']}/accept", data={"destino": "0"}, follow_redirects=True
        )
    )
    assert "El error es ahora la tarea T-" in page
    assert "Hay un error escalado" not in text(client.get(data["url"]))

    # Otra persona ya lo revisó.
    late = client.get(f"{data['url']}/triage/{data['report']}/reject", follow_redirects=True)
    assert "Ese error ya fue aceptado." in text(late)


def test_rejecting_asks_for_the_reason_and_the_ticket_shows_it(client, team, data):
    login(client, team["tec"])
    url = f"{data['url']}/triage/{data['report']}/reject"
    assert "Escribe el motivo" in text(client.post(url, data={"motivo": ""}, follow_redirects=True))
    client.post(url, data={"motivo": "Es del proveedor"})

    assert "Motivo: Es del proveedor" in text(client.get(data["url"] + "/triage"))
    assert "Motivo: Es del proveedor" in text(client.get(f"/tickets/{data['ticket']}"))


@pytest.mark.parametrize("written", ["T-{0}", "{0}", " t-{0} "])
def test_joining_accepts_the_code_of_the_task(client, app, team, data, written):
    login(client, team["tec"])
    url = f"{data['url']}/triage/{data['report']}/join"
    assert "no existe en este proyecto" in text(client.post(url, data={"tarea": "T-99999"}))
    client.post(url, data={"tarea": written.format(data["tasks"][0])})

    with app.app_context():
        project = load_project(data["project"])
        assert pending_reports(project) == []
        assert reviewed_reports(project)[0].tarea.public_id == data["tasks"][0]


def test_receiving_errors_is_switched_in_the_settings(client, app, team, data):
    login(client, team["tec2"])
    url = data["url"] + "/triage/open"
    assert client.post(url, data={"valor": "no"}).status_code == 403

    client.post("/logout")
    login(client, team["tec"])
    assert "Dejar de recibirlos" in text(client.get(data["url"] + "/settings"))
    client.post(url, data={"valor": "no"})

    with app.app_context():
        assert not load_project(data["project"]).recibe_errores


# --- Desde el ticket -------------------------------------------------------------------------


def test_escalating_from_a_ticket(client, app, team, catalog, data):
    number = make_ticket(app, catalog, team["req"]["id"], title="No imprime")
    login(client, team["sup2"])
    assert "Escalar a desarrollo" in text(client.get(f"/tickets/{number}"))

    form = client.get(f"/tickets/{number}/bugs/new")
    assert "No imprime" in text(form) and "Portal" in text(form)

    with app.app_context():
        project = load_project(data["project"]).id

    empty = client.post(f"/tickets/{number}/bugs/new", data={"titulo": "", "proyecto": str(project)})
    assert "Escribe el título del error." in text(empty)

    page = text(
        client.post(
            f"/tickets/{number}/bugs/new",
            data={"titulo": "No imprime", "descripcion": "x", "proyecto": str(project)},
            follow_redirects=True,
        )
    )
    assert "El error quedó por revisar en «Portal»." in page
    assert "Errores escalados" in page and "Por revisar" in page


def test_the_requester_neither_sees_nor_escalates(client, team, data):
    login(client, team["req"])
    page = text(client.get(f"/tickets/{data['ticket']}"))

    assert "Escalar a desarrollo" not in page and "Se cierra</span>" not in page
    assert client.get(f"/tickets/{data['ticket']}/bugs/new").status_code == 403


def test_without_a_project_that_receives_there_is_nothing_to_offer(client, app, team, data):
    with app.app_context():
        set_receives_errors(load_project(data["project"]), False, actor=who(team, "tec"))
        db.session.commit()

    login(client, team["tec"])
    assert "Escalar a desarrollo" not in text(client.get(f"/tickets/{data['ticket']}"))
    page = client.get(f"/tickets/{data['ticket']}/bugs/new", follow_redirects=True)
    assert "Ningún proyecto recibe errores" in text(page)


def test_the_ticket_suggests_resolving_when_the_fix_is_out(client, app, team, data):
    with app.app_context():
        actor, task = who(team, "tec"), load_task(data["tasks"][0])
        link_ticket(task, ticket_by_public_id(data["ticket"]), actor=actor)
        publish_release(release(data), 0, actor=actor)
        db.session.commit()

    login(client, team["sup2"])
    page = text(client.get(f"/tickets/{data['ticket']}"))
    assert f"Lo que se hizo en T-{data['tasks'][0]} ya se publicó" in page

    client.post("/logout")
    login(client, team["req"])
    assert "ya se publicó" not in text(client.get(f"/tickets/{data['ticket']}"))


# --- Cuánto le cuesta a la base --------------------------------------------------------------


def test_more_releases_and_errors_do_not_cost_more_queries(client, app, team, catalog, data):
    login(client, team["tec"])
    paths = [data["url"] + "/releases", data["url"] + "/releases/1", data["url"] + "/triage"]

    def cost() -> list[int]:
        counts = []

        for path in paths:
            with app.app_context(), QueryCounter() as counter:
                client.get(path)

            counts.append(counter.count)

        return counts

    cost()
    before = cost()
    others = [make_ticket(app, catalog, team["req"]["id"], title=f"Falla {n}") for n in range(4)]

    with app.app_context():
        actor, project = who(team, "tec"), load_project(data["project"])

        for n, other in enumerate(others):
            create_release(project, {"nombre": f"3.{n}"}, actor=actor)
            task = new_task(team, project, f"Más {n}", to=("tec2",))
            set_release(task, data["releases"][0], actor=actor)
            report_error(ticket_by_public_id(other), project.id, {"titulo": "Falla"}, actor=actor)

        db.session.commit()
        assert db.session.scalar(db.select(db.func.count(Tarea.id))) == 6

    assert cost() == before
