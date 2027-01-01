"""Registro de tiempo en los tickets (docs/06, RN-292)."""

from datetime import UTC, datetime, timedelta

import pytest

from src.ticketnode.extensions import db
from src.ticketnode.formatting import local_day
from src.ticketnode.models import RegistroTiempo, Ticket
from src.ticketnode.reports.queries import build_report, default_filters
from src.ticketnode.seeds.demo_operations import (
    seed_demo_recurring,
    seed_demo_rules,
    seed_demo_time,
)
from src.ticketnode.tickets.time_entries import can_correct_time, total_minutes
from tests.ticket_helpers import login, person


@pytest.fixture()
def team(make_user):
    return {
        name: make_user(role, username=name)
        for name, role in (
            ("sup", "SUPERVISOR"),
            ("tec", "TECNICO"),
            ("otro", "TECNICO"),
            ("ana", "SOLICITANTE"),
        )
    }


@pytest.fixture()
def ticket(app, catalog, team):
    from src.ticketnode.tickets.service import create_ticket

    with app.app_context():
        made = create_ticket(
            actor=person(team["ana"]["id"]),
            title="Sin red",
            description="Se cayó.",
            category_id=catalog["hardware"],
            priority_id=catalog["medium"],
            location_id=None,
        )
        db.session.commit()
        return made.public_id


def today(app):
    with app.app_context():
        return local_day(datetime.now(UTC)).isoformat()


def add(app, client, ticket, **data):
    data = {"minutos": "45", "fecha": today(app), "nota": "Diagnóstico"} | data
    return client.post(f"/tickets/{ticket}/time/add", data=data, follow_redirects=True)


def total(app, ticket):
    with app.app_context():
        return total_minutes(db.session.scalar(db.select(Ticket).where(Ticket.public_id == ticket)))


def test_logging_correcting_and_voiding_keeps_every_record(app, client, team, ticket):
    login(client, team["tec"])

    assert "45 min" in add(app, client, ticket).get_data(as_text=True)

    with app.app_context():
        first = db.session.query(RegistroTiempo).one().id

    add(app, client, ticket, minutos="60", corrige=str(first))
    assert total(app, ticket) == 60

    page = add(app, client, ticket, minutos="90", corrige=str(first)).get_data(as_text=True)
    assert "alguien lo corrigió" in page

    with app.app_context():
        second = db.session.query(RegistroTiempo).order_by(RegistroTiempo.id.desc()).first().id

    client.post(f"/tickets/{ticket}/time/{second}/void")
    assert total(app, ticket) == 0

    with app.app_context():
        assert db.session.query(RegistroTiempo).count() == 3


@pytest.mark.parametrize("data", [{"minutos": "0"}, {"minutos": "abc"}, {"fecha": "2000-01-01"}])
def test_bad_values_are_rejected(app, client, team, ticket, data):
    login(client, team["tec"])
    add(app, client, ticket, **data)

    assert total(app, ticket) == 0


def test_only_your_own_within_the_window_unless_you_supervise(app, client, team, ticket):
    login(client, team["tec"])
    add(app, client, ticket)

    with app.app_context():
        entry = db.session.query(RegistroTiempo).one()
        later = datetime.now(UTC) + timedelta(days=2)
        tec, other, sup = (person(team[name]["id"]) for name in ("tec", "otro", "sup"))

        assert can_correct_time(tec, entry)
        assert not can_correct_time(tec, entry, now=later)
        assert not can_correct_time(other, entry)
        assert can_correct_time(sup, entry, now=later)


def test_the_requester_never_sees_it(app, client, team, ticket):
    login(client, team["ana"])

    assert "Tiempo dedicado" not in client.get(f"/tickets/{ticket}").get_data(as_text=True)
    assert client.get(f"/tickets/{ticket}/time").status_code == 403
    assert add(app, client, ticket).status_code == 403


def test_the_report_and_the_export_show_it(app, client, team, ticket):
    login(client, team["tec"])
    add(app, client, ticket)

    with app.app_context():
        report = build_report(person(team["sup"]["id"]), default_filters())
        rows = {row.user.username: row.minutes for row in report.technicians}

    assert rows == {"tec": 45, "otro": 0}
    assert "Minutos registrados" in client.get("/tickets/export?formato=csv").get_data(as_text=True)


def test_the_demonstration_brings_scheduled_tickets_and_time(app, seeded):
    with app.app_context():
        assert seed_demo_recurring() == 2
        assert seed_demo_time() > 0
        assert seed_demo_rules() == 2
        assert (seed_demo_recurring(), seed_demo_time(), seed_demo_rules()) == (0, 0, 0)
