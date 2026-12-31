"""La ayuda de cada pantalla (`help.py` y `/help`): qué ve cada rol y que ninguna quede sin tema."""

import re

import pytest

from src.ticketnode.extensions import db
from src.ticketnode.help import TOPICS, topic_key
from src.ticketnode.models import Estado
from tests.test_pages_smoke import ALLOWED
from tests.ticket_helpers import login

ROLES = ("SOLICITANTE", "TECNICO", "SUPERVISOR", "ADMINISTRADOR")


def help_of(client, make_user, role, url="/help"):
    login(client, make_user(role, username=f"ayuda_{role.lower()}"))
    response = client.get(url)

    assert response.status_code == 200

    return response.get_data(as_text=True)


def test_the_keys_are_unique_and_every_topic_says_something():
    assert len({topic.key for topic in TOPICS}) == len(TOPICS)
    assert all(topic.tips and topic.intro for topic in TOPICS)


@pytest.mark.parametrize("role", ROLES)
def test_every_screen_a_role_can_open_has_help_for_it(app, client, make_user, seeded_catalogs, role):
    """Una pantalla nueva sin tema, o con uno que ese rol no ve, hace fallar esta prueba."""
    login(client, make_user(role, username="pantallas"))
    routes = app.url_map.bind("localhost")
    keys = {topic_key(routes.match(url.split("?")[0])[0]) for url in ALLOWED[role] if "/help" not in url}

    assert None not in keys
    for key in keys:
        page = client.get(f"/help?tema={key}").get_data(as_text=True)
        assert "data-help-content" in page, key
        assert page.count('class="help-tip"') > 1


def test_the_most_specific_topic_wins():
    assert topic_key("tickets.new_ticket") == "crear-ticket"
    assert topic_key("tickets.detail") == "ticket"
    assert topic_key("projects.gantt_page") == "gantt"
    assert topic_key("projects.detail") == "proyectos"
    assert topic_key(None) is None


def test_the_requester_receives_nothing_about_the_staff(client, make_user, seeded_catalogs):
    page = help_of(client, make_user, "SOLICITANTE")

    assert "Tú confirmas la solución" in page
    for hidden in ("nota interna", "Gantt", "Reportes", "Auditoría", "Activos", "Atajos"):
        assert hidden not in page
    # Pedir uno ajeno a mano no lo muestra.
    assert "data-help-content" not in client.get("/help?tema=gantt").get_data(as_text=True)


def test_each_role_of_the_staff_sees_its_own_tips(client, make_user, seeded_catalogs):
    technician = help_of(client, make_user, "TECNICO")
    client.post("/logout")
    supervisor = help_of(client, make_user, "SUPERVISOR")

    assert "Escribe un borrador" in technician and "Reasigna sin miedo" not in technician
    assert "Reasigna sin miedo" in supervisor and "Escribe un borrador" not in supervisor
    assert "Tú confirmas la solución" not in technician + supervisor
    assert "Auditoría" not in technician + supervisor


def test_a_module_turned_off_has_no_help(app, client, make_user, seeded_catalogs):
    app.config["PROJECTS_ENABLED"] = False
    app.config["SLA_ENABLED"] = False
    page = help_of(client, make_user, "ADMINISTRADOR")

    assert "Gantt" not in page and "Mis tareas" not in page
    assert "Los objetivos de atención" not in page


def test_the_states_use_the_names_of_the_administrator(app, client, make_user, seeded_catalogs):
    with app.app_context():
        state = db.session.scalar(db.select(Estado).where(Estado.codigo == "EN_PROGRESO"))
        state.nombre_visible, state.descripcion = "En curso <b>", "Lo estamos viendo."
        db.session.commit()

    page = help_of(client, make_user, "SOLICITANTE", "/help?tema=ticket")

    assert "En curso &lt;b&gt;" in page and "Lo estamos viendo." in page
    assert "En progreso" not in page


def test_the_button_points_to_the_topic_of_the_screen(client, make_user, seeded_catalogs):
    login(client, make_user("TECNICO", username="boton"))

    for url, key in (("/tickets/new", "crear-ticket"), ("/absences", "ausencias")):
        page = client.get(url).get_data(as_text=True)
        assert re.search(rf'href="/help\?tema={key}"', page), url
