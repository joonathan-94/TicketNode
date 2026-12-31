"""Las versiones y los errores escalados en un navegador de verdad: el recorrido desde un ticket
hasta su corrección publicada, y la accesibilidad en los dos temas (docs/11, 41.1 septies)."""

import pytest

from src.ticketnode.extensions import db
from src.ticketnode.models import Proyecto
from src.ticketnode.seeds.demo_projects_data import INVENTORY
from src.ticketnode.seeds.demo_tickets.loader import find_demo_tickets
from tests import test_browser, test_browser_gantt
from tests.test_browser import (
    enter,
    expect,
    horizontal_overflow,
    inspect,
    open_page,
    visit,
)

browser = test_browser.browser
live_server = test_browser.live_server
plan = test_browser_gantt.plan


@pytest.fixture()
def ticket(app, plan) -> str:
    with app.app_context():
        return f"/tickets/{find_demo_tickets(['sistema-contable-error'])['sistema-contable-error'].public_id}"


@pytest.fixture()
def visitor(app, plan, live_server, browser):
    problems = []

    with app.app_context():
        project = db.session.scalar(db.select(Proyecto).where(Proyecto.nombre == INVENTORY.name))
        url = f"/projects/{project.public_id}"

    def go(path, *, width=1280, username=INVENTORY.lead):
        page, seen = open_page(browser, live_server)
        problems.append(seen)
        page.set_viewport_size({"width": width, "height": 1500})
        enter(page, username)
        visit(page, path if path.startswith("/tickets") else url + path)

        return page

    yield go

    assert [error for seen in problems for error in seen.errors] == []


def test_an_error_goes_from_the_ticket_to_the_backlog(visitor, ticket):
    page = visitor(ticket, username="diego.soto")
    page.locator(".action-menu summary").first.click()
    page.get_by_role("link", name="Escalar a desarrollo").click()
    dialog = page.get_by_role("dialog")
    # Con un solo proyecto que recibe errores, ya viene elegido.
    dialog.get_by_label("Título").fill("Se pierde lo escrito al guardar")
    dialog.get_by_role("button", name="Escalar").click()
    expect(page.get_by_text("El error quedó por revisar")).to_be_visible()

    page = visitor("/triage")
    card = page.get_by_role("article").filter(has_text="Se pierde lo escrito")
    card.get_by_role("link", name="Aceptar").click()
    page.get_by_role("dialog").get_by_role("button", name="Aceptar").click()
    expect(page.get_by_text("El error es ahora la tarea")).to_be_visible()


def test_a_release_is_published_from_its_page(visitor):
    page = visitor("/releases/2")
    page.get_by_role("link", name="Publicar", exact=True).click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_contain_text("sin terminar")
    dialog.get_by_role("button", name="Publicar").click()

    expect(page.get_by_text("La versión 0.2 fue publicada.")).to_be_visible()
    expect(page.get_by_role("link", name="Corregir")).to_have_count(0)


@pytest.mark.parametrize(
    "path",
    ["/releases", "/releases/1", "/releases/2", "/releases/2/notes", "/releases/new", "/triage"],
)
def test_it_is_accessible_in_both_themes_and_on_a_phone(visitor, path):
    for width in (1280, 390):
        page = visitor(path, width=width)

        assert inspect(page) == {}, (path, width)
        assert not horizontal_overflow(page)


def test_every_tab_is_in_sight_and_the_current_one_on_a_phone(visitor):
    for width in (1280, 1024):
        tabs = visitor("/releases", width=width).locator(".page-tabs")
        assert tabs.evaluate("(n) => n.scrollWidth <= n.clientWidth"), width

    page = visitor("/settings", width=390)
    box = page.locator('.page-tabs [aria-current="page"]').bounding_box()
    assert box["x"] >= 0 and box["x"] + box["width"] <= 390


def test_the_form_of_the_ticket_is_accessible_too(visitor, ticket):
    for width in (1280, 390):
        page = visitor(ticket + "/bugs/new", width=width)

        assert inspect(page) == {}, width
        assert not horizontal_overflow(page)
