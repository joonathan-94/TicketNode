"""Acciones masivas en el listado (docs/06, RN-291)."""

import pytest

from src.ticketnode.extensions import db
from src.ticketnode.models import Grupo, Notificacion, Ticket
from src.ticketnode.tickets.locking import acquire_edit_lock
from tests.ticket_helpers import person


@pytest.fixture()
def team(make_user):
    return {
        name: make_user(role, username=name)
        for name, role in (("sup", "SUPERVISOR"), ("tec", "TECNICO"), ("ana", "SOLICITANTE"))
    }


@pytest.fixture()
def tickets(app, catalog, team):
    from src.ticketnode.tickets.service import create_ticket

    with app.app_context():
        made = [
            create_ticket(
                actor=person(team["ana"]["id"]),
                title=f"Sin red {number}",
                description="Se cayó.",
                category_id=catalog["hardware"],
                priority_id=catalog["medium"],
                location_id=None,
            )
            for number in range(3)
        ]
        db.session.commit()
        return [ticket.id for ticket in made]


def login(client, who):
    client.post("/login", data={"username": who["username"], "password": who["password"]})


def apply(client, ids, **data):
    return client.post("/tickets/bulk/apply", data={"tickets": ids} | data)


def test_group_technician_and_priority_at_once_with_one_notice(app, catalog, client, team, tickets):
    with app.app_context():
        group = Grupo(nombre="Redes")
        db.session.add(group)
        db.session.commit()
        group_id = group.id

    login(client, team["sup"])
    assert "Cambiar los marcados" in client.get("/tickets").get_data(as_text=True)
    review = client.post("/tickets/bulk", data={"tickets": tickets + tickets})
    assert "3 tickets elegidos" in review.get_data(as_text=True)

    page = apply(
        client,
        tickets,
        grupo=group_id,
        tecnico=team["tec"]["id"],
        prioridad=catalog["high"],
        motivo="Caída de la red",
    ).get_data(as_text=True)

    assert "3 cambiados, 0 omitidos." in page

    with app.app_context():
        for ticket in db.session.query(Ticket):
            assert (ticket.grupo_id, ticket.prioridad_id) == (group_id, catalog["high"])
            assert [a.tecnico_id for a in ticket.tecnicos_vigentes] == [team["tec"]["id"]]

        assert db.session.query(Notificacion).filter_by(usuario_id=team["tec"]["id"]).count() == 1


def test_what_cannot_change_is_skipped_with_its_reason(app, catalog, client, team, make_user, tickets):
    other = make_user("TECNICO", username="otro")

    with app.app_context():
        acquire_edit_lock(db.session.get(Ticket, tickets[0]), person(other["id"]))
        db.session.commit()

    login(client, team["sup"])
    page = apply(client, tickets, prioridad=catalog["high"], motivo="Caída").get_data(as_text=True)

    assert "2 cambiados, 1 omitidos." in page
    assert "Lo está editando" in page
    assert "0 cambiados, 3 omitidos." not in page


def test_without_a_reason_nothing_changes(app, catalog, client, team, tickets):
    login(client, team["sup"])
    page = apply(client, tickets, prioridad=catalog["high"]).get_data(as_text=True)

    assert "Indica el motivo" in page

    with app.app_context():
        assert {t.prioridad_id for t in db.session.query(Ticket)} == {catalog["medium"]}


def test_the_technician_cannot_change_many(client, team, tickets):
    login(client, team["tec"])

    assert "Cambiar los marcados" not in client.get("/tickets").get_data(as_text=True)
    assert client.post("/tickets/bulk", data={"tickets": tickets}).status_code == 403
    assert apply(client, tickets).status_code == 403
