"""Incidentes masivos (docs/06, RN-299)."""

import pytest

from src.ticketnode.extensions import db
from src.ticketnode.models import IncidenteMasivo, Notificacion, TicketKind
from src.ticketnode.models.notificacion import NotificationEvent
from tests.ticket_helpers import login, make_ticket, plain_text, ticket_by_public_id

NOTICE = "El correo está caído, estamos trabajando en ello."


@pytest.fixture()
def team(make_user):
    return {
        name: make_user(role, username=name)
        for name, role in (
            ("sup", "SUPERVISOR"),
            ("tec", "TECNICO"),
            ("ana", "SOLICITANTE"),
            ("beto", "SOLICITANTE"),
        )
    }


@pytest.fixture()
def incident(app, client, catalog, team):
    """Un incidente de Ana declarado masivo por el Supervisor, que queda con la sesión."""
    number = make_ticket(
        app, catalog, team["ana"]["id"], [team["ana"]["id"]], title="No sale el correo"
    )
    login(client, team["sup"])
    client.post(f"/tickets/{number}/major-incident", data={"aviso": NOTICE})

    return number


def sign_in(client, user):
    client.post("/logout")
    login(client, user)


def report_as_part_of_it(app, client, catalog, choice):
    response = client.post(
        "/tickets/new",
        data={
            "titulo": "No sale el correo",
            "descripcion": "A mí tampoco.",
            "categoria": catalog["hardware"],
            "prioridad": catalog["medium"],
            "incidente": choice,
        },
    )

    return response.headers["Location"].rsplit("/", 1)[1]


def active(app):
    with app.app_context():
        return db.session.scalar(
            db.select(IncidenteMasivo.id).where(IncidenteMasivo.fecha_fin.is_(None))
        )


def test_everyone_sees_the_notice_but_not_the_ticket(app, client, team, incident):
    with app.app_context():
        told = db.session.scalars(
            db.select(Notificacion.usuario_id).where(
                Notificacion.tipo_evento == NotificationEvent.INCIDENTE_MASIVO
            )
        ).all()
        # Quien lo declara no se avisa a sí mismo.
        assert told == [team["tec"]["id"]]

    sign_in(client, team["beto"])
    page = plain_text(client.get("/dashboard"))
    assert NOTICE in page and "No sale el correo" not in page
    assert client.get(f"/tickets/{incident}").status_code == 404
    assert client.get(f"/tickets/{incident}/major-incident").status_code == 404
    assert client.post(f"/tickets/{incident}/major-incident/retire").status_code == 404


def test_a_new_ticket_joins_it_and_all_are_resolved_together(
    app, client, catalog, team, incident
):
    sign_in(client, team["beto"])
    assert NOTICE in plain_text(client.get("/tickets/new"))
    other = report_as_part_of_it(app, client, catalog, str(active(app)))

    sign_in(client, team["tec"])
    screen = plain_text(client.get(f"/tickets/{incident}/major-incident"))
    assert f"#{other} No sale el correo" in screen

    with app.app_context():
        tickets = [ticket_by_public_id(n) for n in (incident, other)]
        data = {"ticket": [t.id for t in tickets], "solucion": "Se reinició el servidor."}
        data |= {f"version-{t.id}": t.version for t in tickets}

    # Sin confirmar no se resuelve nada.
    client.post(f"/tickets/{incident}/major-incident/resolve", data=data)
    assert active(app) is not None

    client.post(f"/tickets/{incident}/major-incident/resolve", data=data | {"confirmo": "1"})

    with app.app_context():
        states = [ticket_by_public_id(n).estado.codigo for n in (incident, other)]
        assert states == ["RESUELTO", "RESUELTO"]

    assert active(app) is None
    assert NOTICE not in plain_text(client.get("/dashboard"))
    assert "Aviso retirado" in plain_text(client.get(f"/tickets/{incident}"))


def test_choosing_another_problem_leaves_the_ticket_apart(app, client, catalog, team, incident):
    sign_in(client, team["beto"])
    response = client.post(
        "/tickets/new",
        data={
            "titulo": "Mi silla",
            "descripcion": "Rota.",
            "categoria": catalog["hardware"],
            "prioridad": catalog["medium"],
            "incidente": "",
        },
    )
    assert response.status_code == 302

    sign_in(client, team["sup"])
    screen = plain_text(client.get(f"/tickets/{incident}/major-incident"))
    assert "Mi silla" not in screen


def test_it_can_be_retired_and_only_an_incident_can_be_declared(
    app, client, catalog, team, incident
):
    client.post(f"/tickets/{incident}/major-incident", data={"aviso": "Ya queda poco."})
    assert "Ya queda poco." in plain_text(client.get("/dashboard"))
    client.post(f"/tickets/{incident}/major-incident/retire")
    assert active(app) is None

    request = make_ticket(app, catalog, team["ana"]["id"], kind=TicketKind.REQUERIMIENTO)
    assert client.get(f"/tickets/{request}/major-incident").status_code == 404
    client.post(f"/tickets/{incident}/major-incident", data={"aviso": "  "})
    assert active(app) is None
