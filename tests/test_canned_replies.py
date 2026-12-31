"""Las respuestas predefinidas (EVO-36): quién las gestiona, quién las ve y sus marcadores."""

import pytest

from src.ticketnode.extensions import db
from src.ticketnode.models import AdminAuditLog, RespuestaPredefinida, User
from src.ticketnode.seeds.demo_replies import DEMO_REPLIES, seed_demo_replies
from tests.ticket_helpers import login, make_ticket

DATA = {"titulo": "Reiniciar", "texto": "Hola {solicitante}, reinicia el equipo ({ticket})."}


def the_reply(app):
    with app.app_context():
        return db.session.scalar(db.select(RespuestaPredefinida))


@pytest.mark.parametrize("role", ["SUPERVISOR", "ADMINISTRADOR"])
def test_supervision_creates_edits_and_retires_replies_and_it_is_audited(client, app, make_user, role):
    login(client, make_user(role, username="persona"))

    assert client.post("/replies/new", data=DATA).status_code == 302
    reply_id = the_reply(app).id
    assert client.post(f"/replies/{reply_id}/edit", data=DATA | {"texto": "Otro texto"}).status_code == 302
    assert client.post(f"/replies/{reply_id}/deactivate", data={}).status_code == 302

    assert (the_reply(app).texto, the_reply(app).activo) == ("Otro texto", False)
    assert "Reiniciar" in client.get("/replies?estado=inactivo").get_data(as_text=True)

    with app.app_context():
        actions = db.session.scalars(
            db.select(AdminAuditLog.accion)
            .where(AdminAuditLog.entidad_tipo == "respuesta_predefinida")
            .order_by(AdminAuditLog.id)
        ).all()

    assert actions == ["CATALOGO_CREADO", "CATALOGO_MODIFICADO", "CATALOGO_DESACTIVADO"]


@pytest.mark.parametrize("role", ["SOLICITANTE", "TECNICO"])
def test_nobody_else_manages_them(client, app, make_user, role):
    login(client, make_user(role, username="persona"))

    for path in ("/replies", "/replies/new", "/replies/1/edit", "/replies/1/deactivate", "/replies/1/activate"):
        assert client.get(path).status_code == 403, path

    assert client.post("/replies/new", data=DATA).status_code == 403
    assert the_reply(app) is None


def test_two_replies_cannot_share_a_title(client, app, make_user):
    login(client, make_user("SUPERVISOR", username="persona"))
    client.post("/replies/new", data=DATA)

    page = client.post("/replies/new", data=DATA | {"titulo": "REINICIAR"})

    assert "Ya hay una respuesta con ese título." in page.get_data(as_text=True)


def test_the_composer_offers_them_with_their_markers_filled_in(client, app, make_user, catalog):
    staff = make_user("SUPERVISOR", username="persona")
    requester = make_user("SOLICITANTE", username="ana")
    ticket = make_ticket(app, catalog, staff["id"], requester_ids=[requester["id"]])
    login(client, staff)
    client.post("/replies/new", data=DATA)
    url = f"/tickets/{ticket}"
    with app.app_context():
        name = db.session.scalar(db.select(User.nombre).where(User.username == "ana"))
    filled = f"Hola {name}, reinicia el equipo (#{ticket})."

    assert filled in client.get(url).get_data(as_text=True)
    # Sin JavaScript, elegirla vuelve con el texto ya escrito en el editor.
    chosen = client.get(f"{url}?respuesta={the_reply(app).id}").get_data(as_text=True)
    assert f">{filled}</textarea>" in chosen

    client.post("/logout")
    login(client, requester)
    page = client.get(f"{url}?respuesta={the_reply(app).id}").get_data(as_text=True)
    assert "reinicia el equipo" not in page


def test_the_demo_replies_load_once(app, make_user):
    make_user("SUPERVISOR", username="persona")

    with app.app_context():
        assert seed_demo_replies() == len(DEMO_REPLIES)
        assert seed_demo_replies() == 0
