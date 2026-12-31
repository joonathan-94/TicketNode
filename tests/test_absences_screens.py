"""Las pantallas de las ausencias y lo que aportan a otras (docs/06, RN-225 a RN-228)."""

import re
from datetime import timedelta

import pytest

from src.ticketnode.absences.service import cancel_absence
from src.ticketnode.extensions import db
from src.ticketnode.formatting import format_number
from src.ticketnode.models import Ausencia, Notificacion
from src.ticketnode.projects.sprints import create_sprint
from src.ticketnode.tasks.service import set_sprint
from src.ticketnode.tasks.workdays import Workdays
from src.ticketnode.tickets.assignment import assign_technician
from tests import group_helpers
from tests.group_helpers import new_group, user, with_member, with_supervisor
from tests.project_helpers import new_project
from tests.task_helpers import new_task
from tests.test_absences_service import SECRET, ZONE, absent, day, raw
from tests.test_pages_smoke import QueryCounter
from tests.ticket_helpers import (
    login,
    make_ticket,
    plain_text,
    text,
    ticket_by_public_id,
)

people = group_helpers.people


@pytest.fixture()
def team(app, catalog, people):
    app.config["APP_TIMEZONE"] = ZONE

    with app.app_context():
        group = new_group(people)
        with_supervisor(people, group)
        with_member(people, group)

        return {**people, "group_id": group.id}


@pytest.fixture()
def absence(app, team):
    """La de Diego (`tec`), con un motivo que solo ve quien la gestiona."""
    with app.app_context():
        return absent(team, first=3, last=4, motivo="LICENCIA", detalle=SECRET).id


def give_ticket(app, catalog, team, key="tec", count=1):
    """Le asigna `count` tickets nuevos y devuelve el número del último."""
    for _ in range(count):
        number = make_ticket(app, catalog, team["req"]["id"])

        with app.app_context():
            assign_technician(ticket_by_public_id(number), team[key]["id"], actor=user(team, "admin"))
            db.session.commit()

    return number


# --- Quién entra y qué ve --------------------------------------------------------------------


def test_who_can_open_each_page(app, client, team, absence):
    expected = {
        "req": (403, 403, 403, 403),
        "tec2": (200, 200, 403, 403),
        "sup2": (200, 200, 403, 403),
        "tec": (200, 200, 200, 200),
        "sup": (200, 200, 200, 200),
        "admin": (200, 200, 200, 200),
    }
    paths = ("", "/new", f"/{absence}/edit", f"/{absence}/cancel")

    for key, statuses in expected.items():
        login(client, team[key])
        assert tuple(client.get("/absences" + path).status_code for path in paths) == statuses, key

        if statuses[2] == 403:
            assert client.post(f"/absences/{absence}/cancel", data={"version": "1"}).status_code == 403

        client.post("/logout")

    with app.app_context():
        assert not db.session.get(Ausencia, absence).anulada


def test_a_past_or_cancelled_one_does_not_exist_for_others(app, client, team):
    with app.app_context():
        past = absent(team, first=-9, last=-8).id
        gone = absent(team, first=5)
        cancel_absence(gone, actor=user(team, "tec"), expected_version=1)
        db.session.commit()
        gone = gone.id

    login(client, team["tec2"])
    assert [client.get(f"/absences/{i}/edit").status_code for i in (past, gone, 999)] == [404] * 3
    client.post("/logout")
    login(client, team["tec"])
    assert [client.get(f"/absences/{i}/edit").status_code for i in (past, gone)] == [200, 404]


def test_a_colleague_sees_the_days_and_not_the_reason(client, team, absence):
    login(client, team["tec2"])
    page = text(client.get("/absences"))

    assert "Diego Soto" in page and "Reservado" in page
    assert SECRET not in page and "Licencia" not in page
    assert f"/absences/{absence}/edit" not in page
    client.post("/logout")

    login(client, team["sup"])
    page = text(client.get("/absences"))
    assert SECRET in page and "Licencia médica" in page and f"/absences/{absence}/cancel" in page


def test_the_filters_ignore_what_does_not_exist(client, team, absence):
    login(client, team["tec"])

    for query in ("quien=equipo", "quien=999", "quien=%00a", "cuando=nunca", "page=99", "q=" + "a" * 300):
        assert client.get("/absences?" + query).status_code in (200, 400), query

    # «Mi equipo» es del Supervisor: para un Técnico no filtra.
    assert "Diego Soto" in plain_text(client.get("/absences?quien=equipo"))
    assert "No hay ausencias con esos criterios" in plain_text(client.get("/absences?q=nadie"))


def test_the_list_costs_the_same_with_many_people(app, client, team, make_user, catalog):
    login(client, team["admin"])

    def cost():
        with app.app_context(), QueryCounter() as counter:
            assert client.get("/absences").status_code == 200

        return counter.count

    with app.app_context():
        absent(team)

    few = cost()

    for number in range(8):
        extra = make_user("TECNICO", username=f"extra{number}")

        with app.app_context():
            absent({**team, "extra": extra}, "extra")

    assert cost() == few


# --- Registrar, corregir y anular ------------------------------------------------------------


def test_a_technician_registers_their_own(app, client, team):
    login(client, team["tec"])
    page = text(client.get("/absences/new"))

    assert "Elige una persona" not in page
    # Aunque envíe a otra persona, es la suya.
    response = client.post(
        "/absences/new", data=raw(usuario_id=team["tec2"]["id"]), follow_redirects=True
    )

    assert "Se registró la ausencia" in plain_text(response)

    with app.app_context():
        assert db.session.scalar(db.select(Ausencia.usuario_id)) == team["tec"]["id"]


def test_a_supervisor_chooses_among_their_people(app, client, team):
    login(client, team["sup"])
    page = text(client.get(f"/absences/new?persona={team['tec']['id']}"))

    assert "Soto, Diego" in page and "Pizarro" not in page
    assert re.search(rf'value="{team["tec"]["id"]}"\s+selected', page)
    page = plain_text(client.post("/absences/new", data=raw(usuario_id=team["tec2"]["id"])))
    assert "Elige una persona de la lista" in page
    client.post("/absences/new", data=raw(usuario_id=team["tec"]["id"]))

    with app.app_context():
        assert db.session.scalar(db.select(db.func.count(Ausencia.id))) == 1


def test_the_problems_are_shown_with_what_was_written(client, team):
    login(client, team["tec"])
    page = text(client.post("/absences/new", data=raw(5, 4, detalle="No se pierde")))

    assert "El último día no puede ser anterior al primero" in page
    assert "No se pierde" in page and f'value="{day(5)}"' in page


def test_registering_says_how_many_tickets_stay_assigned(app, client, team, catalog):
    number = give_ticket(app, catalog, team, count=2)
    login(client, team["tec"])

    page = plain_text(client.post("/absences/new", data=raw(), follow_redirects=True))
    assert "Tienes 2 tickets en trabajo, que siguen asignados" in page
    client.post("/logout")

    login(client, team["sup"])
    page = text(client.get("/absences"))
    assert f"/reassign?origen={team['tec']['id']}" in page and "2 por repartir" in page

    with app.app_context():
        assert len(ticket_by_public_id(number).tecnicos_vigentes) == 1


def test_editing_and_a_change_made_meanwhile(app, client, team, absence):
    login(client, team["tec"])
    url = f"/absences/{absence}/edit"
    page = text(client.get(url))

    assert f'value="{day(3)}"' in page and SECRET in page
    data = raw(3, 5, motivo="LICENCIA", detalle=SECRET, version="1")
    assert "La ausencia quedó" in plain_text(client.post(url, data=data, follow_redirects=True))
    page = plain_text(client.post(url, data=data, follow_redirects=True))
    assert "Otra persona modificó esta ausencia" in page


def test_cancelling_twice_explains_what_happened(app, client, team, absence):
    login(client, team["sup"])
    url = f"/absences/{absence}/cancel"

    assert "data-confirm" in text(client.get(url))
    page = plain_text(client.post(url, data={"version": "1"}, follow_redirects=True))
    assert "La ausencia fue anulada" in page and "Diego Soto" not in page
    page = plain_text(client.post(url, data={"version": "1"}, follow_redirects=True))
    assert "ya fue anulada" in page


def test_the_notice_opens_the_list(app, client, team, absence):
    login(client, team["sup"])

    with app.app_context():
        notice = db.session.scalar(db.select(Notificacion.id))

    assert client.post(f"/notifications/{notice}/open").headers["Location"].endswith("/absences")


# --- La reasignación -------------------------------------------------------------------------


def test_the_reassignment_says_who_is_away_and_proposes_the_reason(app, client, team, catalog, absence):
    give_ticket(app, catalog, team)
    login(client, team["sup"])
    dates = f"del {day(3):%d-%m-%Y} al {day(4):%d-%m-%Y}"

    page = text(client.get(f"/reassign?origen={team['tec']['id']}"))
    assert f"tiene una ausencia {dates}" in page
    assert f">Ausencia {dates}</textarea>" in page
    assert SECRET not in page and "Licencia" not in page

    # Como destino también se avisa, y se puede elegir igual.
    give_ticket(app, catalog, team, "tec2")
    page = plain_text(client.get(f"/reassign?origen={team['tec2']['id']}"))
    assert f"ausente {dates}" in page


def test_a_reason_that_was_erased_is_not_filled_again(app, client, team, catalog, absence):
    give_ticket(app, catalog, team)
    login(client, team["sup"])
    page = text(client.post("/reassign/review", data={"origen": team["tec"]["id"], "motivo": ""}))

    assert "Indica el motivo" in page and "></textarea>" in page


# --- Los sprints -----------------------------------------------------------------------------


@pytest.fixture()
def sprint(app, team, seeded_catalogs):
    """Dos semanas de lunes a viernes, con Diego y Valentina."""
    with app.app_context():
        project = new_project(team, "tec", members=("tec2",), metodologia="SCRUM")
        monday = day(14 - day().weekday())
        sprint = create_sprint(
            project,
            {
                "nombre": "Sprint 1",
                "fecha_inicio": str(monday),
                "fecha_fin": str(monday + timedelta(days=11)),
                "capacidad": "20",
            },
            actor=user(team, "tec"),
        )
        set_sprint(new_task(team, project), sprint.id, actor=user(team, "tec"))
        db.session.commit()

        return f"/projects/{project.public_id}/sprints/1", (monday - day()).days


def test_a_sprint_tells_who_will_be_away(app, client, team, sprint):
    url, start = sprint
    login(client, team["tec"])

    for path in (url, url + "/edit", url + "/start"):
        assert "ausen" not in plain_text(client.get(path)), path

    with app.app_context():
        # Solo cuentan los días que caen dentro del sprint; el fin de semana, no.
        absent(team, first=start - 4, last=start + 1, motivo="LICENCIA", detalle=SECRET)
        absent(team, "tec2", first=start + 3, jornada="TARDE")
        absent(team, "tec2", first=start + 5, last=start + 6)
        absent(team, "sup", first=start, last=start + 4)
        work, monday = Workdays(), day(start)
        off = work.length(monday, monday + timedelta(days=1)) + work.length(
            monday + timedelta(days=3), monday + timedelta(days=3)
        ) / 2
        total = 2 * work.length(monday, monday + timedelta(days=11))

    for path in (url, url + "/edit"):
        page = plain_text(client.get(path))

        assert f"{format_number(off)} de los {total} días de trabajo del equipo" in page
        assert "Valentina Pizarro" in page and "Marcela" not in page.split("días de trabajo")[1]
        assert "rodilla" not in page and "Licencia" not in page

    page = plain_text(client.get(url + "/start"))
    assert "Diego Soto tiene una ausencia del" in page
    assert "está en curso" in plain_text(client.post(url + "/start", follow_redirects=True))
