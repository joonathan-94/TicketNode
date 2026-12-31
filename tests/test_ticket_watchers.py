"""Menciones en notas internas y observadores de un ticket (docs/06, RN-288 y RN-289)."""

import pytest

from src.ticketnode.extensions import db
from src.ticketnode.models import Notificacion, TicketObservador
from src.ticketnode.models import NotificationEvent as E
from src.ticketnode.tickets.comments import add_comment, edit_comment
from src.ticketnode.tickets.watchers import set_watching
from tests.ticket_helpers import make_ticket, person, ticket_by_public_id


@pytest.fixture()
def team(make_user):
    return {
        "req": make_user("SOLICITANTE", username="req1"),
        "tec": make_user("TECNICO", username="tec"),
        "tec2": make_user("TECNICO", username="ana.rojas"),
        "sup": make_user("SUPERVISOR", username="sup"),
    }


@pytest.fixture()
def ticket(app, catalog, team):
    return make_ticket(app, catalog, team["sup"]["id"], requester_ids=[team["req"]["id"]])


def comment(app, ticket, author, content, kind="INTERNO"):
    with app.app_context():
        created = add_comment(
            ticket_by_public_id(ticket), actor=person(author["id"]), content=content, kind=kind
        )
        db.session.commit()
        return created.id


def watch(app, ticket, who, watching=True):
    with app.app_context():
        set_watching(ticket_by_public_id(ticket), watching, user=person(who["id"]))
        db.session.commit()


def events(app, who):
    with app.app_context():
        return [
            n.tipo_evento
            for n in db.session.query(Notificacion)
            .filter_by(usuario_id=who["id"])
            .order_by(Notificacion.id)
        ]


def login(client, who):
    client.post("/login", data={"username": who["username"], "password": who["password"]})


def test_a_mention_in_a_note_warns_that_person_once(app, ticket, team):
    note = comment(app, ticket, team["tec"], "Mira esto, @ana.rojas.")

    with app.app_context():
        edit_comment(
            ticket_by_public_id(ticket),
            note,
            actor=person(team["tec"]["id"]),
            content="Mira esto, @ana.rojas y @sup",
        )
        db.session.commit()

    assert events(app, team["tec2"]) == [E.TICKET_MENCION]
    assert events(app, team["sup"]) == [E.TICKET_MENCION]


def test_a_mention_in_a_public_comment_or_of_a_requester_warns_nobody(app, ticket, team):
    comment(app, ticket, team["tec"], "Hola @ana.rojas", kind="PUBLICO")
    comment(app, ticket, team["tec"], "Avisen a @req1")

    assert E.TICKET_MENCION not in events(app, team["tec2"])
    assert E.TICKET_MENCION not in events(app, team["req"])


def test_a_watcher_receives_what_the_technicians_receive(app, ticket, team):
    watch(app, ticket, team["sup"])
    comment(app, ticket, team["tec"], "Nota")
    watch(app, ticket, team["sup"], watching=False)
    comment(app, ticket, team["tec"], "Otra nota")

    assert events(app, team["sup"]) == [E.NOTA_INTERNA]


def test_a_mentioned_watcher_gets_one_notice(app, ticket, team):
    watch(app, ticket, team["sup"])
    comment(app, ticket, team["tec"], "@sup mira")

    assert events(app, team["sup"]) == [E.TICKET_MENCION]


def test_the_staff_follows_from_the_ticket_and_the_requester_cannot(app, client, ticket, team):
    login(client, team["req"])
    assert "Seguir" not in client.get(f"/tickets/{ticket}").get_data(as_text=True)
    assert client.post(f"/tickets/{ticket}/follow", data={"seguir": "1"}).status_code == 403
    client.post("/logout")

    login(client, team["tec"])
    client.post(f"/tickets/{ticket}/follow", data={"seguir": "1"})
    page = client.get(f"/tickets/{ticket}").get_data(as_text=True)

    assert "Dejar de seguir" in page
    assert "data-mentions" in page

    with app.app_context():
        assert db.session.query(TicketObservador).one().usuario_id == team["tec"]["id"]
