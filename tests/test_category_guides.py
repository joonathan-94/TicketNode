"""La guía de descripción por categoría (EVO-38)."""

from src.ticketnode.extensions import db
from src.ticketnode.models import Categoria, Ticket
from src.ticketnode.seeds.demo_guides import DEMO_GUIDES, seed_demo_guides
from tests.ticket_helpers import login

GUIDE = "¿Qué impresora es?\n¿Qué pasa?"


def set_guide(app, category_id):
    with app.app_context():
        db.session.get(Categoria, category_id).plantilla_descripcion = GUIDE
        db.session.commit()


def test_the_administrator_writes_and_removes_the_guide(client, app, make_user, catalog):
    login(client, make_user("ADMINISTRADOR", username="persona"))
    url = f"/admin/categories/{catalog['hardware']}/edit"

    for sent, saved in (("  Uno\r\nDos ", "Uno\nDos"), ("", None)):
        client.post(url, data={"nombre": "Hardware", "plantilla_descripcion": sent})

        with app.app_context():
            assert db.session.get(Categoria, catalog["hardware"]).plantilla_descripcion == saved

    page = client.post(url, data={"nombre": "Hardware", "plantilla_descripcion": "x" * 1001})
    assert "Máximo 1000 caracteres." in page.get_data(as_text=True)


def test_the_new_ticket_page_shows_the_guides_and_rejects_an_untouched_one(
    client, app, make_user, catalog
):
    set_guide(app, catalog["hardware"])
    login(client, make_user("SOLICITANTE", username="persona"))
    data = {
        "titulo": "No imprime",
        "categoria": catalog["hardware"],
        "prioridad": catalog["medium"],
        "descripcion": GUIDE.replace("\n", "\r\n"),
    }

    assert "¿Qué impresora es?" in client.get("/tickets/new").get_data(as_text=True)
    page = client.post("/tickets/new", data=data)
    assert "Completa la guía con tus datos" in page.get_data(as_text=True)

    data["descripcion"] = GUIDE + " La del segundo piso no saca nada."
    assert client.post("/tickets/new", data=data).status_code == 302

    with app.app_context():
        assert db.session.scalar(db.select(db.func.count()).select_from(Ticket)) == 1


def test_the_demo_guides_only_fill_empty_ones(app, make_user):
    make_user("SUPERVISOR", username="persona")

    with app.app_context():
        for name in DEMO_GUIDES:
            db.session.add(Categoria(nombre=name, activo=True))

        db.session.commit()

        assert seed_demo_guides() == len(DEMO_GUIDES)
        assert seed_demo_guides() == 0
