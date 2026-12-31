"""Los atajos de los tickets y la hoja impresa, en un navegador de verdad."""

import pytest

from src.ticketnode.extensions import db
from src.ticketnode.models import Ticket
from tests import test_browser
from tests.demo_data import DEMO_PASSWORD
from tests.test_browser import expect, inspect, open_page, sign_in
from tests.test_pages_smoke import ROLE_USERS

browser = test_browser.browser
live_server = test_browser.live_server


@pytest.fixture()
def visit(seeded, live_server, browser):
    def go(path, role="TECNICO", width=1280, **media):
        page, problems = open_page(browser, live_server)
        page.set_viewport_size({"width": width, "height": 844})
        page.emulate_media(reduced_motion="reduce", **media)
        sign_in(page, ROLE_USERS[role], DEMO_PASSWORD)
        page.goto(path)
        page.problems = problems

        return page

    return go


def test_the_ticket_shortcuts_move_search_and_create(visit):
    page = visit("/tickets")
    rows = page.locator("table a[data-row-link]")

    page.keyboard.press("j")
    expect(rows.nth(0)).to_be_focused()
    page.keyboard.press("j")
    expect(rows.nth(1)).to_be_focused()
    page.keyboard.press("k")
    expect(rows.nth(0)).to_be_focused()
    page.keyboard.press("/")
    expect(page.locator("#topbar-search")).to_be_focused()
    # Escribiendo, las teclas son letras.
    page.keyboard.type("jn?")
    expect(page.locator("#topbar-search")).to_have_value("jn?")

    page.locator("h1").click()
    page.keyboard.press("?")
    expect(page.locator("[data-app-shortcuts]")).to_be_visible()
    assert {key: value for key, value in inspect(page).items() if value} == {}
    page.keyboard.press("Escape")
    page.keyboard.press("n")
    page.wait_for_url("**/tickets/new")
    assert page.problems.errors == []


def test_a_requester_has_no_shortcuts(visit):
    page = visit("/tickets", role="SOLICITANTE")

    expect(page.locator("[data-app-shortcuts]")).to_have_count(0)


@pytest.mark.parametrize("width", [1280, 390])
def test_the_printed_ticket_keeps_what_it_says_and_drops_the_controls(app, visit, width):
    with app.app_context():
        number = db.session.scalar(
            db.select(Ticket.public_id).where(Ticket.fecha_cierre.is_(None)).limit(1)
        )

    page = visit(f"/tickets/{number}", width=width, color_scheme="dark")
    expect(page.get_by_role("button", name="Imprimir")).to_be_visible()
    assert {key: value for key, value in inspect(page).items() if value} == {}

    # Como al imprimir desde el navegador.
    page.evaluate("window.dispatchEvent(new Event('beforeprint'))")
    page.emulate_media(media="print")

    for section in ("#actividad", "#archivos", "#historial"):
        expect(page.locator(section)).to_be_visible()

    for control in (".app-topbar", ".ticket-header__actions", ".composer"):
        expect(page.locator(control).first).to_be_hidden()

    expect(page.locator("html")).not_to_have_attribute("data-wd-theme", "dark")
    page.evaluate("window.dispatchEvent(new Event('afterprint'))")
    page.emulate_media(media="screen")
    expect(page.locator("html")).to_have_attribute("data-wd-theme", "dark")
    expect(page.locator("#historial")).to_be_hidden()
    assert page.problems.errors == []
