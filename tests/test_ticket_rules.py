"""Reglas automáticas de los tickets (docs/06, RN-293)."""

import pytest

from src.ticketnode.extensions import db
from src.ticketnode.models import Grupo, Notificacion, ReglaTicket, TicketHistory
from src.ticketnode.ticket_rules.service import (
    TicketRuleInvalid,
    save_rule,
    switch_rule,
)
from src.ticketnode.tickets.service import create_ticket
from tests.ticket_helpers import login, person


@pytest.fixture()
def team(make_user):
    return {
        name: make_user(role, username=name)
        for name, role in (
            ("adm", "ADMINISTRADOR"),
            ("sup", "SUPERVISOR"),
            ("tec", "TECNICO"),
            ("otro", "TECNICO"),
            ("ana", "SOLICITANTE"),
        )
    }


@pytest.fixture()
def group(app):
    with app.app_context():
        made = Grupo(nombre="Redes")
        db.session.add(made)
        db.session.commit()
        return made.id


@pytest.fixture()
def rule(app, team):
    def _rule(on=True, **data):
        with app.app_context():
            actor = person(team["adm"]["id"])
            raw = {"nombre": "Redes", "orden": "10"} | {k: str(v) for k, v in data.items()}
            made = save_rule(None, raw, actor=actor)
            switch_rule(made, on, actor=actor)
            db.session.commit()
            return made.id

    return _rule


def new_ticket(app, catalog, team, priority="medium"):
    with app.app_context():
        ticket = create_ticket(
            actor=person(team["ana"]["id"]),
            title="Sin red",
            description="Se cayó.",
            category_id=catalog["hardware"],
            priority_id=catalog[priority],
        )
        db.session.commit()
        db.session.refresh(ticket)

        return (
            ticket.grupo_id,
            [a.tecnico_id for a in ticket.tecnicos_vigentes],
            ticket.estado.codigo,
        )


def test_it_assigns_and_the_system_signs_the_history(app, catalog, team, group, rule):
    rule(categoria_id=catalog["hardware"], grupo_id=group, tecnico_id=team["tec"]["id"])

    assert new_ticket(app, catalog, team) == (group, [team["tec"]["id"]], "ASIGNADO")

    with app.app_context():
        events = db.session.query(TicketHistory).filter(TicketHistory.contexto.is_not(None))

        assert {e.actor_tipo for e in events if "regla_id" in (e.contexto or {})} == {"SISTEMA"}
        assert db.session.query(Notificacion).filter_by(usuario_id=team["tec"]["id"]).count() == 1


def test_only_the_first_that_matches_assigns_but_all_notify(app, catalog, team, group, rule):
    rule(tecnico_id=team["tec"]["id"])
    rule(nombre="Segunda", orden=20, tecnico_id=team["otro"]["id"], avisar_supervisores="y")

    assert new_ticket(app, catalog, team)[1] == [team["tec"]["id"]]

    with app.app_context():
        assert db.session.query(Notificacion).filter_by(usuario_id=team["sup"]["id"]).count() == 1


def test_one_that_is_off_or_does_not_match_does_nothing(app, catalog, team, rule):
    rule(on=False, tecnico_id=team["tec"]["id"])
    rule(nombre="Alta", prioridad_id=catalog["high"], tecnico_id=team["tec"]["id"])

    assert new_ticket(app, catalog, team) == (None, [], "NUEVO")


def test_an_unavailable_technician_does_not_stop_the_ticket(app, catalog, team, group, rule):
    rule(tecnico_id=team["tec"]["id"], grupo_id=group)

    with app.app_context():
        person(team["tec"]["id"]).activo = False
        db.session.commit()

    assert new_ticket(app, catalog, team) == (group, [], "NUEVO")


@pytest.mark.parametrize("data", [{}, {"tecnico_id": "999999"}, {"grupo_id": "abc"}])
def test_a_rule_needs_something_real_to_do(app, rule, data):
    with pytest.raises(TicketRuleInvalid):
        rule(**data)


def test_the_administrator_manages_them_and_can_try_one(app, client, catalog, team, group):
    new_ticket(app, catalog, team)
    login(client, team["sup"])
    assert client.get("/admin/rules").status_code == 403
    client.post("/logout")
    login(client, team["adm"])

    response = client.post(
        "/admin/rules/new",
        data={"nombre": "A redes", "orden": "1", "grupo_id": group},
        follow_redirects=True,
    )
    page = response.get_data(as_text=True)
    assert "1 ticket en trabajo cumple" in page

    with app.app_context():
        rule_id = db.session.query(ReglaTicket.id).scalar()

    client.post(f"/admin/rules/{rule_id}/switch", data={"encender": "1"})
    assert "Encendida" in client.get("/admin/rules").get_data(as_text=True)
    client.post(f"/admin/rules/{rule_id}/remove")
    assert client.get(f"/admin/rules/{rule_id}").status_code == 404
