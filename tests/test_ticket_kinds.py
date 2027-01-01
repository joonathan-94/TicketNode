"""Incidente o requerimiento (docs/06, RN-297)."""

import pytest

from src.ticketnode.extensions import db
from src.ticketnode.models import TicketHistory, TicketKind
from tests.ticket_helpers import login, make_ticket, plain_text, ticket_by_public_id


@pytest.fixture()
def team(make_user):
    return {
        name: make_user(role, username=name)
        for name, role in (("sup", "SUPERVISOR"), ("ana", "SOLICITANTE"))
    }


def form(catalog, **extra):
    return {
        "titulo": "Necesito un monitor",
        "descripcion": "Para el puesto nuevo.",
        "categoria": catalog["hardware"],
        "prioridad": catalog["medium"],
    } | extra


def test_the_requester_chooses_the_kind_and_the_staff_can_correct_it(app, client, catalog, team):
    login(client, team["ana"])
    response = client.post("/tickets/new", data=form(catalog, tipo="REQUERIMIENTO"))
    number = response.headers["Location"].rsplit("/", 1)[1]
    assert "Requerimiento" in plain_text(client.get(f"/tickets/{number}"))

    client.post("/logout")
    login(client, team["sup"])
    with app.app_context():
        version = ticket_by_public_id(number).version
    client.post(
        f"/tickets/{number}/edit",
        data=form(catalog, tipo="INCIDENTE", version=version),
    )

    with app.app_context():
        assert ticket_by_public_id(number).tipo == TicketKind.INCIDENTE
        entry = db.session.scalars(
            db.select(TicketHistory).order_by(TicketHistory.id.desc())
        ).first()
        assert entry.valor_nuevo == {"tipo": "Incidente"}
        assert entry.valor_anterior == {"tipo": "Requerimiento"}

    assert "Tipo: «Requerimiento» → «Incidente»" in plain_text(client.get(f"/tickets/{number}"))


def test_without_choosing_it_is_an_incident_and_an_unknown_kind_is_rejected(
    app, client, catalog, team
):
    login(client, team["ana"])
    assert client.post("/tickets/new", data=form(catalog, tipo="OTRO")).status_code == 200

    number = make_ticket(app, catalog, team["ana"]["id"])

    with app.app_context():
        assert ticket_by_public_id(number).tipo == TicketKind.INCIDENTE


def test_the_listing_the_export_and_the_reports_filter_by_kind(app, client, catalog, team):
    make_ticket(app, catalog, team["ana"]["id"], title="Se cayó el correo")
    make_ticket(
        app, catalog, team["ana"]["id"], title="Quiero un monitor", kind=TicketKind.REQUERIMIENTO
    )
    login(client, team["sup"])

    listing = plain_text(client.get("/tickets?tipo=REQUERIMIENTO"))
    assert "Quiero un monitor" in listing and "Se cayó el correo" not in listing
    # Un valor que no existe se ignora, como en los demás filtros.
    assert "Se cayó el correo" in plain_text(client.get("/tickets?tipo=x"))

    csv = client.get("/tickets/export?formato=csv&tipo=REQUERIMIENTO").get_data(as_text=True)
    assert "Quiero un monitor" in csv and "Se cayó el correo" not in csv

    report = plain_text(client.get("/reports?tipo=REQUERIMIENTO"))
    assert "Tickets por tipo" in report and "Tipo: Requerimiento" in report
