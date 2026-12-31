"""Las reglas y las tareas que se repiten en un navegador de verdad: los dos temas, tres anchos y el
formulario que muestra solo lo que hace falta. Las reglas están en `test_project_rules.py` y
`test_recurring_tasks.py`."""

import pytest

from src.ticketnode.extensions import db
from src.ticketnode.models import Automatizacion, Proyecto, TareaRecurrente
from src.ticketnode.seeds import seed_demo_projects
from src.ticketnode.seeds.demo_projects_data import (
    FRANCISCA,
    INVENTORY,
    MARCELA,
    NETWORK,
)
from tests import test_browser
from tests.test_browser import expect, horizontal_overflow, inspect

browser = test_browser.browser
live_server = test_browser.live_server


@pytest.fixture()
def data(app, seeded):
    """La dirección del proyecto de la red, con una regla y una tarea que se repite."""
    with app.app_context():
        seed_demo_projects()
        project = db.session.scalar(db.select(Proyecto).where(Proyecto.nombre == NETWORK.name))

        return {
            "url": f"/projects/{project.public_id}",
            "rule": db.session.scalar(
                db.select(Automatizacion.id)
                .where(Automatizacion.proyecto_id == project.id)
                .order_by(Automatizacion.id)
            ),
            "item": db.session.scalar(
                db.select(TareaRecurrente.id)
                .where(TareaRecurrente.proyecto_id == project.id)
                .order_by(TareaRecurrente.id)
            ),
            "scrum": db.session.scalar(
                db.select(Proyecto.public_id).where(Proyecto.nombre == INVENTORY.name)
            ),
        }


@pytest.fixture()
def page(data, live_server, browser):
    page, problems = test_browser.open_page(browser, live_server)
    page.set_default_timeout(10_000)
    test_browser.enter(page, MARCELA)

    yield page

    assert problems.errors == []


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_it_reads_well_at_every_width(page, data, scheme):
    page.emulate_media(color_scheme=scheme)

    for path in (
        "/automation",
        f"/rules/{data['rule']}",
        f"/rules/{data['rule']}/edit",
        "/recurring/new",
        f"/recurring/{data['item']}/edit",
    ):
        for width in (360, 800, 1366):
            page.set_viewport_size({"width": width, "height": 800})
            test_browser.visit(page, data["url"] + path)
            assert (inspect(page), horizontal_overflow(page)) == ({}, []), (path, width)


def test_the_form_shows_only_what_the_frequency_needs(page, data):
    page.goto(f"{data['url']}/recurring/new")
    frequency = page.get_by_label("Se repite")
    every = page.get_by_label("Cada cuántas semanas o meses")
    monday, day = page.get_by_label("Lunes"), page.get_by_label("Qué día del mes")
    expect(monday).to_be_visible()
    expect(day).to_be_hidden()

    frequency.select_option("MENSUAL")
    expect(day).to_be_visible()
    expect(monday).to_be_hidden()

    frequency.select_option("DIARIA")
    expect(every).to_be_hidden()


def test_a_rule_is_tried_turned_on_and_removed(page, data):
    page.goto(f"{data['url']}/rules/new")
    page.get_by_label("Nombre").fill("Avisar lo que se asigna")
    page.get_by_label("Cuándo actúa").select_option("ASIGNADA")
    page.get_by_label("Avisar", exact=True).select_option("SEGUIDORES")
    page.get_by_role("button", name="Crear y ver qué haría").click()
    expect(page.get_by_role("heading", name="Qué haría ahora")).to_be_visible()

    page.get_by_role("button", name="Encender").click()
    expect(page.get_by_role("button", name="Apagar")).to_be_visible()

    page.get_by_role("link", name="Quitar").click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_contain_text("Lo que hizo no se deshace.")
    dialog.get_by_role("button", name="Quitar").click()
    expect(page.get_by_text("La regla «Avisar lo que se asigna» se quitó.")).to_be_visible()


@pytest.mark.parametrize("person, kind, count", [(FRANCISCA, "scrum", 13), (MARCELA, "kanban", 12)])
def test_the_tabs_of_a_project_fit_in_one_row(data, live_server, browser, person, kind, count):
    page, _problems = test_browser.open_page(browser, live_server)
    test_browser.enter(page, person)
    page.goto(f"{data['url'] if kind == 'kanban' else f'/projects/{data["scrum"]}'}/automation")

    for width in (1366, 1440, 1536, 1680, 1920):
        page.set_viewport_size({"width": width, "height": 900})
        tops = page.locator(".page-tabs__tab").evaluate_all(
            "tabs => tabs.map(tab => tab.getBoundingClientRect().top)"
        )
        assert len(tops) == count and len(set(tops)) == 1, width


def test_it_does_not_need_javascript(data, live_server, browser):
    context = browser.new_context(base_url=live_server.url, java_script_enabled=False)
    page = context.new_page()
    test_browser.enter(page, MARCELA)
    page.goto(f"{data['url']}/recurring/new")
    expect(page.get_by_label("Qué día del mes")).to_be_visible()
    page.get_by_label("Título").fill("Ordenar el cuarto de servidores")
    page.get_by_label("Viernes").check()
    page.get_by_role("button", name="Programar").click()
    expect(page.get_by_text("quedó programada")).to_be_visible()
    page.get_by_role("link", name="Quitar Ordenar el cuarto de servidores").click()
    page.get_by_role("button", name="Quitar").click()
    expect(page.get_by_text("ya no se repite")).to_be_visible()
    context.close()
