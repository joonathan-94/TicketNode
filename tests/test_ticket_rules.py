"""Reglas automáticas de los tickets (docs/06, RN-293)."""

from datetime import UTC, datetime, timedelta

import pytest

from src.ticketnode.extensions import db
from src.ticketnode.models import (
    Estado,
    Grupo,
    Notificacion,
    ReglaTicket,
    TicketHistory,
)
from src.ticketnode.models.regla_ticket import RuleTrigger
from src.ticketnode.scheduler import run_ticket_reminders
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


# --- Por tiempo (RN-294) ------------------------------------------------------


@pytest.fixture()
def timed(app, team):
    def _timed(on=True, **data):
        with app.app_context():
            actor = person(team["adm"]["id"])
            state = db.session.query(Estado.id).filter_by(codigo="NUEVO").scalar()
            raw = {"nombre": "Detenido", "orden": "10", "estado_id": str(state), "horas": "8"}
            raw |= {"avisar_supervisores": "y"} | data
            made = save_rule(None, raw, actor=actor, trigger=RuleTrigger.TIEMPO_EN_ESTADO)
            switch_rule(made, on, actor=actor)
            db.session.commit()
            return made.id

    return _timed


def remind(app, days=30):
    with app.app_context():
        later = datetime.now(UTC) + timedelta(days=days)
        return run_ticket_reminders(later)


def test_a_stopped_ticket_is_reminded_only_once(app, catalog, team, timed):
    new_ticket(app, catalog, team)
    # Ya estaba creado, pero su plazo se cumple después de encenderla.
    timed(avisar_solicitantes="y")

    assert remind(app, days=0) == (0, 0)
    assert remind(app) == (1, 0)
    assert remind(app, days=60) == (0, 0)

    with app.app_context():
        told = {n.usuario_id: n.mensaje for n in db.session.query(Notificacion)}

        assert "La regla" in told[team["sup"]["id"]]
        # Al Solicitante no se le nombra la regla.
        assert "regla" not in told.get(team["ana"]["id"], "")
        history = db.session.query(TicketHistory).filter_by(tipo_evento="REGLA_APLICADA").one()
        assert (history.actor_tipo, history.visibilidad) == ("SISTEMA", "INTERNO")


def test_what_was_already_late_when_switched_on_is_left_alone(app, catalog, team, timed):
    new_ticket(app, catalog, team)
    rule_id = timed()

    with app.app_context():
        db.session.get(ReglaTicket, rule_id).encendida_desde = datetime.now(UTC) + timedelta(days=20)
        db.session.commit()

    assert remind(app) == (0, 0)


def test_off_or_in_another_state_does_not_remind(app, catalog, team, timed):
    new_ticket(app, catalog, team)
    timed(on=False)

    assert remind(app) == (0, 0)


def test_a_time_rule_never_acts_on_creation(app, catalog, team, timed):
    timed()
    new_ticket(app, catalog, team)

    with app.app_context():
        assert db.session.query(Notificacion).filter_by(usuario_id=team["sup"]["id"]).count() == 0


@pytest.mark.parametrize("data", [{"horas": "0"}, {"estado_id": "999"}, {"avisar_supervisores": ""}])
def test_a_time_rule_needs_a_state_a_time_and_someone_to_tell(app, catalog, timed, data):
    with pytest.raises(TicketRuleInvalid):
        timed(**data)


def test_the_screens_of_a_time_rule(app, client, catalog, team):
    new_ticket(app, catalog, team)
    login(client, team["adm"])

    assert "En el estado" in client.get("/admin/rules/new?tipo=tiempo").get_data(as_text=True)

    with app.app_context():
        state = db.session.query(Estado.id).filter_by(codigo="NUEVO").scalar()

    response = client.post(
        "/admin/rules/new?tipo=tiempo",
        data={"nombre": "Sin tomar", "orden": "1", "estado_id": state, "horas": "4",
              "avisar_tecnicos": "y"},
        follow_redirects=True,
    )
    assert "0 tickets ya pasaron el plazo y 1 todavía no" in " ".join(
        response.get_data(as_text=True).split()
    )
    assert "Sin tomar" in client.get("/admin/rules").get_data(as_text=True)
