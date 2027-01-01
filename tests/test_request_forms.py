"""Formularios de requerimientos (docs/06, RN-300)."""

import pytest

from src.ticketnode.extensions import db
from src.ticketnode.models import (
    AdminAuditLog,
    FormularioRequerimiento,
    Ticket,
    TicketKind,
)
from tests.ticket_helpers import login, plain_text


@pytest.fixture()
def team(make_user):
    return {
        name: make_user(role, username=name)
        for name, role in (("adm", "ADMINISTRADOR"), ("sup", "SUPERVISOR"), ("ana", "SOLICITANTE"))
    }


def definition(catalog, name="Cuenta nueva", **extra):
    rows = [
        ("Nombre de la persona", "TEXTO", "1", ""),
        ("Fecha de ingreso", "FECHA", "", ""),
        ("Área", "LISTA", "1", "Ventas\nOperaciones"),
        ("¿Necesita correo?", "SI_NO", "", ""),
    ]
    data = {"nombre": name, "categoria": catalog["hardware"], "descripcion": "Alta de personal"}

    for number, (label, kind, required, options) in enumerate(rows):
        data |= {
            f"campo-{number}-etiqueta": label,
            f"campo-{number}-tipo": kind,
            f"campo-{number}-obligatorio": required,
            f"campo-{number}-opciones": options,
        }

    return data | extra


def saved(app):
    with app.app_context():
        return db.session.scalars(db.select(FormularioRequerimiento)).one()


def request_it(client, form, catalog, **answers):
    return client.post(
        f"/tickets/new?formulario={form.id}",
        data={
            "titulo": form.nombre,
            "descripcion": "Solicitud: Cuenta nueva.",
            "categoria": catalog["networks"],
            "tipo": "INCIDENTE",
            "prioridad": catalog["medium"],
        }
        | answers,
    )


@pytest.fixture()
def account(app, client, catalog, team):
    login(client, team["adm"])
    client.post("/admin/request-forms/new", data=definition(catalog))
    client.post("/logout")
    login(client, team["ana"])

    return saved(app)


def test_the_form_sets_the_kind_and_category_and_keeps_the_answers(
    app, client, catalog, team, account
):
    page = plain_text(client.get(f"/tickets/new?formulario={account.id}"))
    assert "Fecha de ingreso" in page and "Alta de personal" in page

    response = request_it(
        client,
        account,
        catalog,
        **{"dato-1": "Luis Rojas", "dato-2": "2027-01-04", "dato-3": "Ventas", "dato-4": "Sí"},
    )
    number = response.headers["Location"].rsplit("/", 1)[1]

    with app.app_context():
        ticket = db.session.scalars(db.select(Ticket).where(Ticket.public_id == number)).one()
        # Lo que fija el formulario manda sobre lo enviado.
        assert (ticket.tipo, ticket.categoria_id) == (TicketKind.REQUERIMIENTO, catalog["hardware"])
        assert ticket.datos_formulario[1] == {
            "pregunta": "Fecha de ingreso",
            "respuesta": "04-01-2027",
        }

    detail = plain_text(client.get(f"/tickets/{number}"))
    assert "Datos de la solicitud" in detail and "Luis Rojas" in detail


def test_a_missing_or_invalid_answer_creates_nothing(app, client, catalog, account):
    response = request_it(
        client, account, catalog, **{"dato-2": "mañana", "dato-3": "Otra", "dato-4": "quizás"}
    )
    page = plain_text(response)
    assert response.status_code == 200

    for message in (
        "Responde esta pregunta.",
        "Escribe una fecha válida.",
        "Elige una opción de la lista.",
        "Elige sí o no.",
    ):
        assert message in page

    with app.app_context():
        assert db.session.scalar(db.select(db.func.count(Ticket.id))) == 0


def test_changing_the_form_keeps_old_answers_and_a_disabled_one_is_not_offered(
    app, client, catalog, team, account
):
    number = request_it(
        client, account, catalog, **{"dato-1": "Luis", "dato-3": "Ventas"}
    ).headers["Location"].rsplit("/", 1)[1]
    client.post("/logout")
    login(client, team["adm"])
    client.post(
        f"/admin/request-forms/{account.id}/edit",
        data={
            "nombre": "Cuenta nueva",
            "categoria": catalog["hardware"],
            "campo-0-clave": "1",
            "campo-0-etiqueta": "Nombre completo",
            "campo-0-tipo": "TEXTO",
        },
    )

    assert [f["clave"] for f in saved(app).campos] == ["1"]
    assert "Nombre de la persona" in plain_text(client.get(f"/tickets/{number}"))

    client.post(f"/admin/request-forms/{account.id}/switch", data={"activo": "0"})
    assert client.get(f"/tickets/new?formulario={account.id}").status_code == 404
    assert "Solicitudes habituales" not in plain_text(client.get("/tickets/new"))

    with app.app_context():
        actions = db.session.scalars(
            db.select(AdminAuditLog.accion).where(
                AdminAuditLog.entidad_tipo == "formulario_requerimiento"
            )
        ).all()
        assert len(actions) == 3


@pytest.mark.parametrize(
    "broken",
    [
        {"nombre": ""},
        {"campo-2-opciones": " "},
        {"campo-1-etiqueta": "Área"},
        {"campo-0-tipo": "ARCHIVO"},
    ],
)
def test_a_wrong_definition_is_not_saved(app, client, catalog, team, broken):
    login(client, team["adm"])
    response = client.post("/admin/request-forms/new", data=definition(catalog) | broken)
    assert response.status_code == 200

    with app.app_context():
        assert db.session.scalar(db.select(db.func.count(FormularioRequerimiento.id))) == 0


def test_only_the_administrator_manages_them(client, team):
    login(client, team["sup"])
    assert client.get("/admin/request-forms").status_code == 403
