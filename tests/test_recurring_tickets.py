"""Tickets programados (docs/06, RN-290)."""

from datetime import date, datetime, timedelta

import pytest

from src.ticketnode import scheduler
from src.ticketnode.extensions import db
from src.ticketnode.models import Categoria, Ticket, TicketHistory, TicketRecurrente
from src.ticketnode.recurring_tickets.service import RecurringError, save_recurring
from tests.sla_helpers import at
from tests.ticket_helpers import person

# Lunes 16 de noviembre de 2026.
MONDAY = at(16, 9)


@pytest.fixture()
def team(make_user):
    return {
        "sup": make_user("SUPERVISOR", username="sup"),
        "tec": make_user("TECNICO", username="tec"),
    }


@pytest.fixture()
def program(app, catalog, team):
    def _program(**changes):
        with app.app_context():
            raw = {
                "titulo": "Cambiar el tóner",
                "descripcion": "Revisar las impresoras.",
                "categoria_id": str(catalog["hardware"]),
                "prioridad_id": str(catalog["medium"]),
                "frecuencia": "SEMANAL",
                "cada": "1",
                "dias_semana": [1],
                "fecha_inicio": MONDAY.date().isoformat(),
            } | changes
            item = save_recurring(None, raw, actor=person(team["sup"]["id"]))
            # «Hoy» es el de las pruebas, no el del equipo.
            item.proxima_fecha = date.fromisoformat(raw["fecha_inicio"])
            db.session.commit()
            return item.id

    return _program


def run(app, now=MONDAY):
    with app.app_context():
        return scheduler.run_recurring_tickets(now)


def tickets(app):
    with app.app_context():
        return db.session.query(Ticket).count()


def test_it_creates_one_ticket_per_date(app, program):
    item_id = program()

    assert run(app) == (1, 0)
    assert run(app) == (0, 0)

    with app.app_context():
        ticket = db.session.query(Ticket).one()
        event = db.session.query(TicketHistory).filter_by(tipo_evento="TICKET_CREADO").one()

        assert (ticket.titulo, ticket.recurrente_id) == ("Cambiar el tóner", item_id)
        assert event.actor_tipo == "SISTEMA"
        assert "programado" in event.detalle
        assert db.session.get(TicketRecurrente, item_id).proxima_fecha == date(2026, 11, 23)


def test_a_date_on_a_day_off_waits_for_the_next_workday(app, program):
    program(fecha_inicio="2026-11-21", dias_semana=[6])

    assert run(app, at(21, 9)) == (0, 0)
    assert run(app, at(23, 9)) == (1, 0)


def test_after_days_without_the_scheduler_only_one_is_created(app, program):
    program(frecuencia="DIARIA", dias_semana=[])

    assert run(app, MONDAY + timedelta(days=4)) == (1, 0)
    assert tickets(app) == 1


def test_a_deactivated_category_does_not_stop_it(app, catalog, program):
    program()

    with app.app_context():
        db.session.get(Categoria, catalog["hardware"]).activo = False
        db.session.commit()

    assert run(app) == (1, 0)

    with app.app_context():
        assert db.session.query(Ticket).one().categoria.codigo == "SIN_CLASIFICAR"


def test_the_problems_name_their_fields(app, program):
    with pytest.raises(RecurringError) as error:
        program(categoria_id="", dias_semana=[])

    assert set(error.value.problems) == {"categoria_id", "dias_semana"}


def test_the_supervisor_manages_them_and_the_technician_cannot(app, client, catalog, team):
    def login(who):
        client.post("/login", data={"username": who["username"], "password": who["password"]})

    login(team["tec"])
    assert client.get("/recurring-tickets").status_code == 403
    client.post("/logout")
    login(team["sup"])
    response = client.post(
        "/recurring-tickets/new",
        data={
            "titulo": "Respaldos",
            "descripcion": "Probar una restauración.",
            "categoria_id": catalog["hardware"],
            "prioridad_id": catalog["medium"],
            "frecuencia": "MENSUAL",
            "cada": "1",
            "dia_mes": "1",
            "fecha_inicio": datetime.now().date().isoformat(),
        },
    )
    assert response.status_code == 302
    page = client.get("/recurring-tickets").get_data(as_text=True)
    assert "Respaldos" in page and "Cada mes, el día 1" in page

    with app.app_context():
        item_id = db.session.query(TicketRecurrente.id).scalar()

    client.post(f"/recurring-tickets/{item_id}/switch", data={"pausar": "1"})
    assert "En pausa" in client.get("/recurring-tickets").get_data(as_text=True)
    client.post(f"/recurring-tickets/{item_id}/remove")
    assert client.get(f"/recurring-tickets/{item_id}/edit").status_code == 404
