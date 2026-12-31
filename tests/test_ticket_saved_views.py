"""Las vistas guardadas del listado de tickets (EVO-42)."""

from src.ticketnode.extensions import db
from src.ticketnode.models import VistaGuardada
from tests.ticket_helpers import login


def stored() -> list[tuple]:
    views = db.session.scalars(db.select(VistaGuardada).order_by(VistaGuardada.id))

    return [(view.nombre, view.parametros) for view in views]


def test_saving_opening_changing_and_deleting_a_view(client, app, make_user, catalog):
    login(client, make_user("TECNICO", username="persona"))
    query = f"q=correo&prioridad={catalog['high']}&vista=todos&categoria=99999"

    response = client.post(f"/tickets/views/new?{query}", data={"nombre": " Correo "})
    assert response.status_code == 302

    with app.app_context():
        # Solo lo que el listado entiende y con su mismo orden por defecto.
        assert stored() == [
            ("Correo", {"q": ["correo"], "prioridad": [str(catalog["high"])], "vista": ["todos"]})
        ]
        view_id = db.session.scalar(db.select(VistaGuardada.id))

    page = client.get(response.headers["Location"]).get_data(as_text=True)
    assert f"guardada={view_id}" in page
    assert "Con cambios" not in page
    assert 'class="sidebar-views"' in client.get("/dashboard").get_data(as_text=True)

    changed = f"/tickets?q=otra&guardada={view_id}"
    assert "Con cambios" in client.get(changed).get_data(as_text=True)
    client.post(f"/tickets/views/{view_id}/update?q=otra&vista=abiertos&guardada={view_id}")
    again = client.post("/tickets/views/new", data={"nombre": "correo"})
    assert "Ya tienes una vista con ese nombre." in again.get_data(as_text=True)
    client.post(f"/tickets/views/{view_id}/edit", data={"nombre": "Otra"})

    with app.app_context():
        assert stored() == [("Otra", {"q": ["otra"], "vista": ["abiertos"]})]

    client.post(f"/tickets/views/{view_id}/delete")

    with app.app_context():
        assert stored() == []


def test_views_are_personal_and_only_for_the_staff(client, app, make_user, catalog):
    login(client, make_user("TECNICO", username="persona"))
    client.post("/tickets/views/new", data={"nombre": "Mía"})

    with app.app_context():
        view_id = db.session.scalar(db.select(VistaGuardada.id))

    client.post("/logout")
    login(client, make_user("SUPERVISOR", username="otra"))
    assert client.post(f"/tickets/views/{view_id}/delete").status_code == 404
    assert "Mía" not in client.get("/tickets").get_data(as_text=True)

    client.post("/logout")
    login(client, make_user("SOLICITANTE", username="ajena"))
    assert client.get("/tickets/views/new").status_code == 403
    assert "saved-views" not in client.get("/tickets").get_data(as_text=True)
