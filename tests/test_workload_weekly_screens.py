"""Las pantallas de la carga por semana y los avisos al asignar una tarea (docs/06, RN-231 y RN-233).
El cálculo está en `test_workload_weekly.py`."""

import re

import pytest

from src.ticketnode.extensions import db
from src.ticketnode.models import Grupo
from src.ticketnode.tickets.assignment import assign_technician
from src.ticketnode.workload import notices, weekly
from tests import group_helpers, project_helpers
from tests.group_helpers import with_member
from tests.project_helpers import new_project, team_project, who
from tests.task_helpers import load_project, load_task, move, new_task
from tests.test_absences_service import SECRET, absent, day
from tests.test_pages_smoke import QueryCounter
from tests.test_project_views import switch
from tests.ticket_helpers import (
    login,
    make_ticket,
    plain_text,
    text,
    ticket_by_public_id,
)

people = group_helpers.people
base_team = project_helpers.team


@pytest.fixture()
def team(app, base_team):
    """Marcela (`sup`) supervisa a Diego (`tec`). Valentina (`tec2`) no tiene grupo."""
    app.config["APP_TIMEZONE"] = "America/Santiago"

    with app.app_context():
        with_member(base_team, db.session.get(Grupo, base_team["group_id"]))

    return base_team


@pytest.fixture()
def project(app, team):
    """Privado, de Diego, con Valentina y Matías (`sup2`)."""
    with app.app_context():
        return new_project(team, "tec", members=("tec2", "sup2")).public_id


def add(app, team, project, *args, **options) -> int:
    """El número de una tarea nueva."""
    with app.app_context():
        return new_task(team, load_project(project), *args, **options).public_id


def absent_soon(app, team, key="tec", first=3, last=4):
    with app.app_context():
        absent(team, key, first, last, detalle=SECRET)

    return f"del {day(first):%d-%m-%Y} al {day(last):%d-%m-%Y}"


def person_url(team, key) -> str:
    return f"/workload/people/{team[key]['id']}"


def send(client, url, **data) -> str:
    response = client.post(url, data=data, follow_redirects=True)
    assert response.status_code == 200, url

    return text(response)


# --- Las pantallas ----------------------------------------------------------------------------


def test_who_can_open_each_page(client, team):
    expected = {
        "req": (403, 403, 403),
        "tec": (200, 200, 404),
        "tec2": (200, 404, 404),
        "sup": (200, 200, 404),
        "sup2": (200, 404, 404),
        "admin": (200, 200, 200),
    }

    for key, codes in expected.items():
        switch(client, team[key])
        urls = ("/workload/weekly", person_url(team, "tec"), person_url(team, "tec2"))
        found = [client.get(url).status_code for url in urls]
        assert found == [*codes[:2], 200 if key == "tec2" else codes[2]], key

    # Un Solicitante no tiene carga, y nadie, un número que no existe.
    assert client.get(person_url(team, "req")).status_code == 404
    assert client.get("/workload/people/999999999999999999999").status_code == 404


def test_a_technician_only_sees_their_own(client, team):
    login(client, team["tec"])
    # Sin filtros que no servirían de nada: ni en la página ni en la dirección.
    page = text(client.get("/workload/weekly?q=Valentina&grupo=1"))

    assert person_url(team, "tec") in page and person_url(team, "tec2") not in page
    assert 'action="/workload/weekly"' not in page
    assert "Es una estimación" in page


def test_the_week_of_each_person(app, client, team, project):
    add(app, team, project, "Cablear", to=("tec",), fecha_fin=str(day(1)), estimacion="6")
    login(client, team["admin"])
    page = client.get("/workload/weekly")

    assert "0 tickets · 1 tarea" in plain_text(page)
    names = re.findall(r'/workload/people/\d+">([^<]+)<', page.get_data(as_text=True))
    assert names == sorted(names, key=lambda name: name.split()[-1])
    # Las dos páginas de la carga se enlazan, y el color nunca va solo.
    assert 'href="/workload"' in text(page) and 'href="/workload/weekly"' in text(client.get("/workload"))
    assert "badge-tone-green" in text(page) and "Con espacio" in text(page)


def test_what_makes_up_the_week(app, client, team, project, catalog):
    task = add(app, team, project, "Cablear", to=("tec",), fecha_fin=str(day(1)), estimacion="6")
    number = make_ticket(app, catalog, team["req"]["id"])

    with app.app_context():
        assign_technician(ticket_by_public_id(number), team["tec"]["id"], actor=who(team, "admin"))
        db.session.commit()

    login(client, team["tec"])
    page = client.get(person_url(team, "tec"))
    assert f'href="/tasks/{task}"' in text(page) and "Cablear" in text(page)
    assert "1 ticket activo" in plain_text(page)
    assert "Otros proyectos" not in text(page)
    # Reasignar es de Supervisión.
    assert "Reasignar" not in text(page)
    listed = re.search(r'href="(/tickets\?[^"]+)">Ver el ticket activo', text(page)).group(1)
    assert client.get(listed.replace("&amp;", "&")).status_code == 200

    # Marcela no participa en el proyecto: ve las horas y nada más.
    switch(client, team["sup"])
    page = text(client.get(person_url(team, "tec")))
    assert "Otros proyectos" in page and "Reasignar tickets" in page
    assert "Cablear" not in page and f"/tasks/{task}" not in page
    assert "Renovación de equipos" not in page


def test_a_project_shows_the_load_of_its_people(app, client, team):
    with app.app_context():
        number = team_project(team, members=("tec",)).public_id

    login(client, team["sup"])
    link = f"/workload/weekly?proyecto={number}"
    assert link in text(client.get(f"/projects/{number}"))
    page = text(client.get(link))
    assert "Diego Soto" in page and "Renovación de equipos" in page

    # Un Técnico no la ve, y un proyecto ajeno no filtra ni se nombra.
    switch(client, team["tec"])
    assert link not in text(client.get(f"/projects/{number}"))
    switch(client, team["sup2"])
    page = text(client.get(link))
    assert "Matías Fuentes" in page and "Renovación de equipos" not in page


def test_the_filters_survive_the_pages(monkeypatch, client, team):
    monkeypatch.setattr(weekly, "PAGE_SIZE", 2)
    login(client, team["admin"])
    page = text(client.get("/workload/weekly?q=1"))

    assert re.search(r'href="/workload/weekly\?[^"]*q=1[^"]*page=2|href="/workload/weekly\?[^"]*page=2[^"]*q=1', page)
    assert "Nadie coincide" in text(client.get("/workload/weekly?q=nadie"))

    for wrong in ("?grupo=x", "?proyecto=99999999999999999999999", "?page=0", "?q=%25"):
        assert client.get(f"/workload/weekly{wrong}").status_code == 200, wrong


def test_with_the_module_off_only_tickets_are_left(app, client, team, project):
    app.config["PROJECTS_ENABLED"] = False
    login(client, team["admin"])

    assert "Tareas" not in text(client.get(person_url(team, "tec")))
    assert "tareas" not in plain_text(client.get("/workload/weekly")).split("Es una estimación")[1]


def test_who_is_away_shows_in_the_ticket_load(app, client, team):
    when = absent_soon(app, team)
    login(client, team["tec2"])
    page = text(client.get("/workload"))

    # Todo el personal ve los días, nunca el motivo.
    assert f"Ausente {when}" in page
    assert SECRET not in page and "Vacaciones" not in page


# --- Al asignar -------------------------------------------------------------------------------


def test_the_form_says_who_is_away_on_those_dates(app, client, team, project):
    when = absent_soon(app, team)
    login(client, team["tec"])

    # Una tarea nueva no tiene fechas: se miran los próximos días.
    assert f"Diego Soto · ausente {when}" in text(client.get(f"/projects/{project}/tasks/new"))

    after = add(app, team, project, "Después", fecha_inicio=str(day(20)), fecha_fin=str(day(22)))
    assert "· ausente" not in text(client.get(f"/tasks/{after}/edit"))


def test_creating_a_task_warns_about_an_absence(app, client, team, project):
    when = absent_soon(app, team)
    login(client, team["tec2"])
    page = send(
        client, f"/projects/{project}/tasks/new", titulo="Cablear", responsables=str(team["tec"]["id"]),
        fecha_inicio=str(day(2)), fecha_fin=str(day(5)),
    )

    # La tarea se crea igual: solo informa.
    assert "fue creada" in page
    assert f"Diego Soto tiene una ausencia {when}, en las fechas de T-" in page
    assert SECRET not in page


def test_an_absence_on_other_days_says_nothing(app, client, team, project):
    absent_soon(app, team)
    login(client, team["tec2"])
    page = send(
        client, f"/projects/{project}/tasks/new", titulo="Cablear", responsables=str(team["tec"]["id"]),
        fecha_inicio=str(day(10)), fecha_fin=str(day(12)),
    )

    assert "fue creada" in page and "tiene una ausencia" not in page


def test_only_a_new_person_or_new_dates_warn(app, client, team, project):
    absent_soon(app, team)
    task = add(app, team, project, "Cablear", to=("tec",), fecha_inicio=str(day(10)), fecha_fin=str(day(11)))
    login(client, team["tec"])

    def edit(**changes):
        with app.app_context():
            version = load_task(task).version

        data = {
            "titulo": "Cablear", "responsables": str(team["tec"]["id"]), "version": version,
            "fecha_inicio": str(day(10)), "fecha_fin": str(day(11)), **changes,
        }

        return "tiene una ausencia" in send(client, f"/tasks/{task}/edit", **data)

    assert edit(titulo="Cablear la sala") is False
    assert edit(fecha_inicio=str(day(3))) is True
    # Ya se avisó: cambiar otra cosa no lo repite.
    assert edit(fecha_inicio=str(day(3)), titulo="Otro título") is False


def test_changing_one_field_warns_too(app, client, team, project):
    absent_soon(app, team)
    task = add(app, team, project, "Cablear", fecha_inicio=str(day(3)), fecha_fin=str(day(4)))
    login(client, team["tec"])

    def save(field, **data):
        with app.app_context():
            version = load_task(task).version

        return send(client, f"/tasks/{task}/fields/{field}", version=version, **data)

    person = str(team["tec"]["id"])
    assert "tiene una ausencia" in save("assignees", responsables=person)
    assert "tiene una ausencia" not in save("assignees", responsables=[person, str(team["tec2"]["id"])])
    assert "tiene una ausencia" in save("dates", fecha_inicio=str(day(4)), fecha_fin=str(day(5)))


def test_assigning_many_at_once_warns_once_per_person(app, client, team, project):
    absent_soon(app, team)
    dates = {"fecha_inicio": str(day(3)), "fecha_fin": str(day(4))}
    numbers = [add(app, team, project, name, **dates) for name in ("Uno", "Dos")]
    done = add(app, team, project, "Hecha", **dates)

    with app.app_context():
        move(team, load_task(done))
        marked = [f"{number}-{load_task(number).version}" for number in (*numbers, done)]

    login(client, team["tec"])
    page = send(
        client, f"/projects/{project}/tasks/bulk/assignees", tarea=marked, responsables=str(team["tec"]["id"])
    )

    assert page.count("Diego Soto tiene una ausencia") == 1
    # De la terminada no hay nada que avisar.
    assert "en las fechas de 2 de estas tareas" in page


def test_a_ticket_task_warns_too(app, client, team, catalog):
    when = absent_soon(app, team)
    number = make_ticket(app, catalog, team["req"]["id"])
    login(client, team["tec2"])
    url = f"/tickets/{number}/tasks/new"

    assert f"Diego Soto · ausente {when}" in text(client.get(url))
    page = send(client, url, titulo="Pedir el repuesto", responsable=str(team["tec"]["id"]), fecha_fin=str(day(4)))
    assert "Tarea agregada." in page and "Diego Soto tiene una ausencia" in page


def test_the_overload_is_only_told_to_who_can_see_it(app, client, team, project):
    """Matías participa en el proyecto, pero no supervisa a Diego."""
    data = {"titulo": "Migrar todo", "responsables": str(team["tec"]["id"]), "estimacion": "90",
            "fecha_inicio": str(day(0)), "fecha_fin": str(day(3))}

    login(client, team["sup2"])
    page = send(client, f"/projects/{project}/tasks/new", **data)
    assert "fue creada" in page and "horas estimadas de" not in page

    switch(client, team["tec"])
    page = send(client, f"/projects/{project}/tasks/new", **data)
    assert "Diego Soto queda con" in page and "horas estimadas de" in page


def test_a_task_that_fits_says_nothing(app, client, team, project):
    login(client, team["tec"])
    page = send(
        client, f"/projects/{project}/tasks/new", titulo="Corta", responsables=str(team["tec"]["id"]),
        estimacion="1", fecha_inicio=str(day(0)), fecha_fin=str(day(7)),
    )

    assert "fue creada" in page and "queda con" not in page


def test_too_many_notices_are_summed_up(app, client, team, project, monkeypatch):
    monkeypatch.setattr(notices, "MAX_NOTICES", 1)

    for key in ("tec", "tec2", "sup2"):
        absent_soon(app, team, key)

    login(client, team["tec"])
    chosen = [str(team[key]["id"]) for key in ("tec", "tec2", "sup2")]
    page = send(
        client, f"/projects/{project}/tasks/new", titulo="Entre todos", responsables=chosen,
        fecha_inicio=str(day(3)), fecha_fin=str(day(4)),
    )

    assert page.count("tiene una ausencia") == 1
    assert "Hay otros 2 avisos" in page


def test_the_page_costs_few_queries(app, client, team, project):
    for key in ("tec", "tec2"):
        add(app, team, project, f"De {key}", to=(key,), fecha_fin=str(day(2)), estimacion="4")

    login(client, team["admin"])
    client.get("/workload/weekly")

    with app.app_context(), QueryCounter() as counter:
        client.get("/workload/weekly")

    assert counter.count <= 16
