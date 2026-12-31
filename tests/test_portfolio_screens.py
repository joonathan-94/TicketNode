"""Las pantallas de los portafolios (docs/11, 41.1 duodecies). Sus reglas están en
`test_portfolios.py`."""

import re

import pytest

from src.ticketnode.extensions import db
from src.ticketnode.models import Portafolio, Proyecto
from src.ticketnode.projects.portfolios import set_portfolio_archived
from tests import group_helpers, project_helpers
from tests.project_helpers import new_project, team_project, who
from tests.task_helpers import milestone_type, new_task
from tests.test_pages_smoke import BUDGET_PAGE, get
from tests.test_portfolios import act, day, linked, new_portfolio
from tests.ticket_helpers import login, plain_text, text

people = group_helpers.people
team = project_helpers.team
INDEX = "/projects/portfolios"


@pytest.fixture()
def made(app, team):
    """Uno con un proyecto que ven Diego y su Supervisora, y otro que solo ve Valentina."""
    with app.app_context():
        shared = team_project(
            team, members=("tec",), nombre="Red <nueva>", fecha_inicio=day(-20), fecha_fin=day(-1)
        )
        new_task(team, shared, "Corte", by="sup", tipo_id=milestone_type(), fecha_fin=day(8))
        act(team, shared, "start")
        private = new_project(team, "tec2", nombre="Secreto de Valentina")
        portfolio = new_portfolio(team, shared, private, by="admin", description="Todo <al> día")

        return {
            "id": portfolio.id,
            "url": f"{INDEX}/{portfolio.id}",
            "shared": shared.public_id,
            "shared_id": shared.id,
            "private_id": private.id,
        }


def test_who_opens_each_screen(client, app, team, made):
    with app.app_context():
        alone = new_project(team, "tec2", nombre="Otro")
        foreign = new_portfolio(team, alone, by="admin", name="Ajeno").id

    expected = {
        "tec": (200, 200, 404, 403, 403),
        "tec2": (200, 200, 200, 403, 403),
        "sup2": (200, 200, 200, 200, 200),
        "admin": (200, 200, 200, 200, 200),
        "req": (403, 403, 403, 403, 403),
    }

    for key, statuses in expected.items():
        login(client, team[key])
        urls = (INDEX, made["url"], f"{INDEX}/{foreign}", f"{INDEX}/new", f"{made['url']}/edit")
        assert tuple(client.get(url).status_code for url in urls) == statuses, key
        client.post("/logout")

    login(client, team["admin"])
    assert client.get(f"{INDEX}/999999").status_code == 404


@pytest.mark.parametrize("action", ["archive", "restore", "edit"])
def test_a_technician_cannot_change_one(client, app, team, made, action):
    login(client, team["tec"])
    assert client.post(f"{made['url']}/{action}", data={"nombre": "Mío"}).status_code == 403

    with app.app_context():
        portfolio = db.session.get(Portafolio, made["id"])
        assert (portfolio.nombre, portfolio.activo) == ("Modernización", True)


def test_a_hidden_project_leaves_no_trace(client, team, made):
    login(client, team["tec"])

    for url in (INDEX, made["url"], f"{made['url']}?periodo=12"):
        page = text(client.get(url))
        assert "Secreto" not in page and "Valentina" not in page, url

    page = client.get(made["url"])
    assert "Hay un proyecto más que no puedes ver: no cuenta en estas cifras." in plain_text(page)
    # Tampoco los botones de quien los gestiona.
    assert "Editar" not in plain_text(page) and "Archivar" not in plain_text(page)

    client.post("/logout")
    login(client, team["sup"])
    form = text(client.get(f"{made['url']}/edit"))
    assert "Tiene además un proyecto que no puedes ver" in form and "Secreto" not in form

    client.post("/logout")
    login(client, team["sup2"])
    page = plain_text(client.get(made["url"]))
    assert "No puedes ver ninguno de sus proyectos. Tiene 2, privados o de otros grupos." in page


def test_one_that_became_personal_is_not_announced_when_editing(client, app, team, made):
    login(client, team["sup"])
    edit_url = f"{made['url']}/edit"
    assert "que no puedes ver" in text(client.get(edit_url))

    with app.app_context():
        db.session.execute(
            db.update(Proyecto)
            .where(Proyecto.nombre.contains("Secreto"))
            .values(metodologia="PERSONAL")
        )
        db.session.commit()

    assert "que no puedes ver" not in text(client.get(edit_url))


def test_its_page(client, team, made):
    login(client, team["sup"])
    page = client.get(made["url"])
    found = plain_text(page)

    assert "Todo &lt;al&gt; día" in text(page) and "Red &lt;nueva&gt;" in text(page)
    assert "Atrasados 1" in found and "Proyectos terminados 0 de 1" in found
    assert "Se pasa de su término" in found and "Hito por cumplir" in found
    # Lo que dibuja, también en palabras.
    lane = re.search(r'<svg class="roadmap__lane"[^>]*aria-label="([^"]+)"', text(page)).group(1)
    assert "y se extiende hasta el" in lane and "Hitos: Corte," in lane
    assert f'href="/projects/{made["shared"]}"' in text(page)


def test_a_period_that_leaves_some_out(client, app, team, made):
    with app.app_context():
        far = team_project(team, nombre="Lejano", fecha_inicio=day(400), fecha_fin=day(430))
        undated = team_project(team, nombre="Sin fechas")
        number = new_portfolio(team, far, undated, name="Futuro").id

    login(client, team["sup"])
    page = plain_text(client.get(f"{INDEX}/{number}?periodo=6"))
    assert "Ningún proyecto cae en este período." in page
    assert "1 proyecto fuera de este período." in page and "1 proyecto sin fechas: aparecerá aquí" in page
    # Uno que no existe muestra todo.
    page = text(client.get(f"{INDEX}/{number}?periodo=nunca"))
    assert re.search(r'aria-current="true">Todo<', page) and "roadmap__bar" in page


def test_creating_and_editing_from_the_form(client, app, team, made):
    login(client, team["sup"])
    page = client.post(f"{INDEX}/new", data={"nombre": "", "proyectos": [made["shared_id"]]})
    assert "Escribe el nombre del portafolio." in text(page)
    # Lo marcado se conserva para corregir.
    assert re.search(rf'value="{made["shared_id"]}"\s+checked', text(page))

    page = client.post(
        f"{INDEX}/new", data={"nombre": "Nuevo", "proyectos": [made["shared_id"]]}, follow_redirects=True
    )
    assert "Creaste el portafolio «Nuevo»." in plain_text(page)

    page = client.post(f"{INDEX}/new", data={"nombre": "Ajeno", "proyectos": [made["private_id"]]})
    assert "ya no se puede agregar" in text(page)

    edit = f"{made['url']}/edit"
    form = text(client.get(edit))
    version = re.search(r'name="version" value="(\d+)"', form).group(1)
    assert re.search(rf'value="{made["shared_id"]}"\s+checked', form)
    page = client.post(edit, data={"nombre": "Sin proyectos míos", "version": version}, follow_redirects=True)
    assert "El portafolio se actualizó." in plain_text(page)

    with app.app_context():
        assert linked(db.session.get(Portafolio, made["id"])) == {"Secreto de Valentina"}

    page = client.post(edit, data={"nombre": "Tarde", "version": version}, follow_redirects=True)
    assert "Otra persona cambió este portafolio" in plain_text(page)


def test_archiving_from_its_page(client, team, made):
    login(client, team["sup"])
    page = client.post(f"{made['url']}/archive", follow_redirects=True)
    assert "El portafolio se archivó." in plain_text(page) and "Restaurar" in plain_text(page)
    assert "Modernización" not in plain_text(client.get(INDEX))
    assert "Modernización" in plain_text(client.get(f"{INDEX}?vista=archivados"))

    client.post("/logout")
    login(client, team["tec"])
    assert client.get(made["url"]).status_code == 404
    # La vista de los archivados es de quien los gestiona.
    assert "Modernización" not in plain_text(client.get(f"{INDEX}?vista=archivados"))


def test_from_a_project_to_its_portfolios(client, app, team, made):
    login(client, team["tec"])
    assert f'href="{made["url"]}"' in text(client.get(f"/projects/{made['shared']}"))
    assert f'href="{INDEX}"' in text(client.get("/projects"))

    with app.app_context():
        set_portfolio_archived(db.session.get(Portafolio, made["id"]), True, actor=who(team, "admin"))
        db.session.commit()

    assert f'href="{made["url"]}"' not in text(client.get(f"/projects/{made['shared']}"))


def test_the_empty_screens(client, app, team):
    login(client, team["tec"])
    assert "Ninguno de tus proyectos está en un portafolio." in text(client.get(INDEX))
    client.post("/logout")
    login(client, team["sup"])
    assert "Todavía no hay portafolios." in text(client.get(INDEX))
    assert "No hay portafolios archivados." in text(client.get(f"{INDEX}?vista=archivados"))

    with app.app_context():
        number = new_portfolio(team).id

    assert "Agregar proyectos" in text(client.get(f"{INDEX}/{number}"))
    assert "Todavía sin proyectos" in text(client.get(INDEX))


@pytest.mark.parametrize("key", ["tec", "sup"])
def test_the_pages_do_few_queries(client, team, made, key):
    login(client, team[key])

    for url in (INDEX, made["url"]):
        response, queries = get(client, url)
        assert response.status_code == 200 and queries <= BUDGET_PAGE, (url, queries)
