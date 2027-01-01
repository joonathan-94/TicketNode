"""Cuánto cuesta una petición mínima autenticada (revisión previa a `v0.7.0`).

`test_pages_smoke` pone techos con margen a las pantallas completas; estos son exactos y
miden lo que toda pantalla paga antes de hacer su trabajo. Medido antes del cambio: tres
consultas en una pantalla completa (usuario, **rol** y contador de notificaciones) porque el
rol se cargaba aparte, de forma perezosa, en el primer lugar que lo miraba.

`load_user` trae el usuario con su rol en una sola consulta. Con la configuración en la base
de datos (`v0.7.0`, entrega 2) cada petición autenticada lee además la tabla `configuracion`
(los límites de sesión se comprueban en todas): **una** consulta, la primera vez que algo la
necesita, sea cual sea el número de parámetros que la petición lea. El coste actual es: el
usuario con su rol, la configuración y el contador de la campana.

Dos pantallas añadieron lo suyo a toda página: las vistas guardadas de la barra lateral, solo del
personal (`v2.4.0`), y los avisos de incidentes masivos, de todas las personas (`v2.8.0`). Son
cuatro consultas para un Solicitante y cinco para el personal. Si alguien añade otra consulta por
petición (o deshace una de estas), esto falla.
"""

import pytest
from sqlalchemy import event

from src.ticketnode.extensions import db
from tests.ticket_helpers import login

ROLES = ["SOLICITANTE", "TECNICO", "SUPERVISOR", "ADMINISTRADOR"]


def _statements(client, url):
    seen = []

    def record(_conn, _cursor, statement, *_rest):
        seen.append(" ".join(statement.split()))

    with client.application.app_context():
        event.listen(db.engine, "before_cursor_execute", record)
        try:
            response = client.get(url)
        finally:
            event.remove(db.engine, "before_cursor_execute", record)

    return response, seen


# Una pantalla que no consulta nada propio: lo que cuesta es solo lo que paga cualquier
# petición autenticada. («Mi cuenta» lo fue hasta `v0.8.0`, cuando empezó a mostrar la
# actividad de acceso de la cuenta.)
MINIMAL_PAGE = "/account/password"


@pytest.mark.parametrize("role", ROLES)
def test_a_minimal_page_pays_only_what_the_layout_needs(client, make_user, role):
    login(client, make_user(role))

    response, statements = _statements(client, MINIMAL_PAGE)

    assert response.status_code == 200
    # El usuario con su rol, la configuración, las vistas guardadas (solo el personal), los
    # incidentes masivos y el contador de la campana.
    views = [] if role == "SOLICITANTE" else ["FROM vistas_guardadas"]
    expected = ["FROM usuarios", "FROM configuracion", *views, "FROM incidentes_masivos", "FROM notificaciones"]

    assert len(statements) == len(expected), statements

    for table, statement in zip(expected, statements, strict=True):
        assert table in statement, statement


@pytest.mark.parametrize("role", ROLES)
def test_the_role_comes_with_the_user_not_in_a_query_of_its_own(client, make_user, role):
    login(client, make_user(role))

    _response, statements = _statements(client, MINIMAL_PAGE)

    assert not any(s.startswith("SELECT roles.") for s in statements), statements
    assert "JOIN roles" in statements[0], statements[0]


@pytest.mark.parametrize("url", ["/static/css/app.css", "/no-existe", "/health"])
def test_what_needs_no_person_does_not_load_the_user(client, make_user, url):
    # Un estático, una URL sin ruta y `/health` no leen la sesión: ni una consulta por el
    # usuario (antes, cada CSS e imagen lo cargaba) ni la protección de la sesión.
    login(client, make_user("TECNICO"))

    _response, statements = _statements(client, url)

    assert not any("FROM usuarios" in s for s in statements), statements


def test_the_notification_poll_costs_three_queries(client, make_user):
    # La consulta que el navegador repite cada 30 segundos en cada pestaña abierta.
    login(client, make_user("TECNICO"))

    response, statements = _statements(client, "/notifications/unread-count")

    assert response.get_json() == {"unread": 0}
    assert len(statements) == 3, statements
