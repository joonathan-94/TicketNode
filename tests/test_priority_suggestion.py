"""Prioridad sugerida por impacto y urgencia (docs/06, RN-298)."""

import pytest

from src.ticketnode.extensions import db
from src.ticketnode.models import AdminAuditLog, CeldaPrioridad, Prioridad
from src.ticketnode.tickets.priority_matrix import suggested_priority
from tests.ticket_helpers import login, make_ticket, plain_text, ticket_by_public_id


@pytest.fixture()
def team(make_user):
    return {
        name: make_user(role, username=name)
        for name, role in (("adm", "ADMINISTRADOR"), ("sup", "SUPERVISOR"), ("ana", "SOLICITANTE"))
    }


def priority_ids(app) -> dict:
    with app.app_context():
        return {p.codigo: p.id for p in db.session.scalars(db.select(Prioridad))}


def cells(ids, **changed):
    base = {
        (1, 1): "BAJA", (1, 2): "BAJA", (1, 3): "MEDIA",
        (2, 1): "BAJA", (2, 2): "MEDIA", (2, 3): "ALTA",
        (3, 1): "MEDIA", (3, 2): "ALTA", (3, 3): "CRITICA",
    }
    data = {f"celda-{i}-{u}": ids[code] for (i, u), code in base.items()}

    return data | {f"celda-{key}": ids[code] for key, code in changed.items()}


def test_the_suggestion_never_changes_the_priority_by_itself(app, client, catalog, team):
    login(client, team["ana"])
    response = client.post(
        "/tickets/new",
        data={
            "titulo": "Sin red",
            "descripcion": "Nadie puede trabajar.",
            "categoria": catalog["hardware"],
            "prioridad": catalog["medium"],
            "impacto": "3",
            "urgencia": "3",
        },
    )
    number = response.headers["Location"].rsplit("/", 1)[1]
    page = plain_text(client.get(f"/tickets/{number}"))
    assert "gran parte de la organización" in page
    # La sugerencia es para quien puede cambiar la prioridad.
    assert "Prioridad sugerida" not in page

    with app.app_context():
        assert ticket_by_public_id(number).prioridad_id == catalog["medium"]

    client.post("/logout")
    login(client, team["sup"])
    assert "Cambiar a la sugerida" in plain_text(client.get(f"/tickets/{number}"))
    # El enlace llega con la sugerida elegida; el motivo se sigue pidiendo.
    form = client.get(f"/tickets/{number}/priority?sugerida=1").get_data(as_text=True)
    assert f'value="{priority_ids(app)["CRITICA"]}" selected' in " ".join(form.split())


def test_staff_can_set_impact_and_urgency_later_and_it_stays_in_the_history(
    app, client, catalog, team
):
    number = make_ticket(app, catalog, team["ana"]["id"])
    login(client, team["sup"])

    with app.app_context():
        version = ticket_by_public_id(number).version

    client.post(
        f"/tickets/{number}/edit",
        data={
            "titulo": "Problema con el correo",
            "descripcion": "No puedo enviar mensajes.",
            "categoria": catalog["hardware"],
            "tipo": "INCIDENTE",
            "impacto": "2",
            "urgencia": "3",
            "version": version,
        },
    )

    with app.app_context():
        ticket = ticket_by_public_id(number)
        assert (ticket.impacto, ticket.urgencia) == (2, 3)

    page = plain_text(client.get(f"/tickets/{number}"))
    assert "Urgencia: — → «Alta: impide trabajar»" in page


@pytest.mark.parametrize("values", [{"impacto": "4"}, {"urgencia": "0"}])
def test_a_level_that_does_not_exist_is_rejected(app, client, catalog, team, values):
    login(client, team["ana"])
    response = client.post(
        "/tickets/new",
        data={
            "titulo": "Sin red",
            "descripcion": "Nada.",
            "categoria": catalog["hardware"],
            "prioridad": catalog["medium"],
        }
        | values,
    )

    assert response.status_code == 200


def test_only_the_administrator_changes_the_matrix_and_it_is_audited(app, client, catalog, team):
    login(client, team["sup"])
    assert client.get("/admin/priority-matrix").status_code == 403
    client.post("/logout")
    login(client, team["adm"])
    assert client.get("/admin/priority-matrix").status_code == 200

    ids = priority_ids(app)
    client.post("/admin/priority-matrix", data=cells(ids, **{"1-1": "CRITICA"}))

    with app.app_context():
        assert suggested_priority(1, 1).id == ids["CRITICA"]
        # Solo se guarda lo que cambió.
        assert db.session.scalar(db.select(db.func.count(CeldaPrioridad.id))) == 1
        entry = db.session.scalars(
            db.select(AdminAuditLog).where(AdminAuditLog.entidad_tipo == "matriz_prioridad")
        ).one()
        assert list(entry.valor_nuevo) == ["Bajo: una persona / Baja: puede esperar"]
        assert suggested_priority(3, None) is None
