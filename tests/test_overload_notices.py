"""El aviso de sobrecarga (docs/06, RN-287)."""

import pytest

from src.ticketnode import scheduler, settings
from src.ticketnode.configuration import forget_cached_settings
from src.ticketnode.extensions import db
from src.ticketnode.models import (
    Notificacion,
    NotificationEvent,
    TicketTechnician,
    User,
)
from src.ticketnode.tickets.assignment import assign_technician
from tests.ticket_helpers import make_ticket, person, ticket_by_public_id


@pytest.fixture()
def team(make_user):
    return {
        "tec": make_user("TECNICO", username="tec"),
        "sup": make_user("SUPERVISOR", username="sup"),
    }


@pytest.fixture(autouse=True)
def threshold(app, monkeypatch):
    monkeypatch.setitem(app.config, settings.WORKLOAD_HIGH_ACTIVE_TICKETS.key, 2)


def assign_one(app, catalog, team):
    public_id = make_ticket(app, catalog, team["sup"]["id"])

    with app.app_context():
        assign_technician(
            ticket_by_public_id(public_id), team["tec"]["id"], actor=person(team["sup"]["id"])
        )
        db.session.commit()


def run(app):
    with app.app_context():
        forget_cached_settings()
        return scheduler.run_overload_notices()


def notices(app):
    with app.app_context():
        return [
            n.usuario_id
            for n in db.session.query(Notificacion)
            .filter_by(tipo_evento=NotificationEvent.CARGA_ALTA.value)
            .order_by(Notificacion.usuario_id)
        ]


def test_it_warns_once_when_the_threshold_is_reached(app, catalog, team):
    assign_one(app, catalog, team)
    assert run(app) == (0, 0)

    assign_one(app, catalog, team)
    assert run(app) == (1, 0)
    assert run(app) == (0, 0)
    assert notices(app) == sorted([team["tec"]["id"], team["sup"]["id"]])


def test_it_warns_again_only_after_going_below(app, catalog, team):
    assign_one(app, catalog, team)
    assign_one(app, catalog, team)
    run(app)

    with app.app_context():
        assignment = db.session.query(TicketTechnician).first()
        assignment.fecha_desasignacion = db.func.now()
        db.session.commit()

    assert run(app) == (0, 0)

    with app.app_context():
        assert db.session.get(User, team["tec"]["id"]).fecha_aviso_sobrecarga is None

    assign_one(app, catalog, team)
    assert run(app) == (1, 0)


def test_a_threshold_of_zero_turns_it_off(app, catalog, team, monkeypatch):
    assign_one(app, catalog, team)
    assign_one(app, catalog, team)
    monkeypatch.setitem(app.config, settings.WORKLOAD_HIGH_ACTIVE_TICKETS.key, 0)

    assert run(app) == (0, 0)
