"""La ayuda en un navegador de verdad: el botón «?», su panel, `/help` y la ventana de los atajos."""

import pytest

from tests import test_browser, test_browser_gantt
from tests.demo_data import DEMO_PASSWORD
from tests.test_browser import expect, inspect, open_page, sign_in
from tests.test_browser_motion import finish, running
from tests.test_pages_smoke import ROLE_USERS

browser = test_browser.browser
live_server = test_browser.live_server
plan = test_browser_gantt.plan
gantt = test_browser_gantt.visitor


@pytest.fixture()
def visit(seeded, live_server, browser):
    def go(role, url="/dashboard", width=1280, **media):
        page, problems = open_page(browser, live_server)
        page.set_viewport_size({"width": width, "height": 844})
        page.emulate_media(**media)
        sign_in(page, ROLE_USERS[role], DEMO_PASSWORD)
        page.goto(url)
        page.problems = problems

        return page

    return go


def test_the_button_opens_the_help_of_the_screen_without_leaving_it(visit):
    page = visit("TECNICO", "/tickets/new")
    page.fill("#titulo", "Lo que ya escribí")
    page.get_by_role("link", name="Ayuda de esta pantalla").click()
    panel = page.locator("dialog.help-panel")

    expect(panel).to_be_visible()
    expect(panel.get_by_role("heading", name="Crear un ticket")).to_be_visible()
    assert {"help-panel-in", "help-rise"} <= set(running(page))
    finish(page)
    page.keyboard.press("Escape")
    expect(panel).to_be_hidden()
    expect(page.locator("[data-help-open]")).to_be_focused()
    expect(page.locator("#titulo")).to_have_value("Lo que ya escribí")

    # Se abre otra vez y se cierra pulsando fuera.
    page.locator("[data-help-open]").click()
    expect(panel).to_be_visible()
    page.mouse.click(100, 400)
    expect(panel).to_be_hidden()
    assert page.problems.errors == []


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("width", [1280, 390, 320])
def test_the_panel_and_the_page_are_accessible(visit, width, scheme):
    page = visit("SUPERVISOR", "/tickets", width, color_scheme=scheme, reduced_motion="reduce")
    page.locator("[data-help-open]").click()
    expect(page.locator("dialog.help-panel")).to_be_visible()

    assert page.evaluate("document.getAnimations().length") == 0
    # El botón nuevo cabe en la barra superior también en el celular más angosto.
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert not any(inspect(page).values())
    page.goto("/help?tema=ticket")
    page.locator(".help-topic > summary").first.click()
    assert not any(inspect(page).values())
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def test_if_the_help_does_not_arrive_the_link_opens_its_page(visit):
    page = visit("SOLICITANTE")
    failed = []

    def fail_once(route):
        if route.request.resource_type == "fetch":
            failed.append(route.request.url)
            route.abort()
        else:
            route.continue_()

    page.route("**/help?*", fail_once)
    page.locator("[data-help-open]").click()
    page.wait_for_url("**/help?tema=inicio")
    assert failed


def test_searching_opens_only_what_matches(visit):
    page = visit("SOLICITANTE", "/help")
    field = page.get_by_label("Buscar en la ayuda")
    topics = page.locator(".help-topic:visible")
    total = topics.count()

    field.fill("CONTRASENA")
    expect(topics.filter(has_text="Mi cuenta")).to_have_attribute("open", "")
    assert 0 < topics.count() < total
    field.fill("zzz")
    expect(topics).to_have_count(0)
    expect(page.get_by_text("No encontramos nada con esas palabras")).to_be_visible()
    field.fill("")
    expect(topics).to_have_count(total)
    expect(page.locator(".help-topic[open]")).to_have_count(0)


def test_the_shortcuts_window_lights_the_key_that_is_pressed(plan, gantt):
    page = gantt()
    page.locator("[data-help-open]").click()
    page.locator("dialog.help-panel").get_by_role("button", name="Atajos de teclado").click()
    window = page.locator("dialog[data-shortcuts]")

    expect(window).to_be_visible()
    expect(page.locator("dialog.help-panel")).to_be_hidden()
    page.keyboard.press("J")
    expect(window.locator('[data-key="j"]')).to_have_class("shortcuts__keys is-pressed")
    expect(window.locator('[data-key="j"]')).to_have_class("shortcuts__keys")
    page.keyboard.press("Shift+ArrowLeft")
    expect(window.locator('[data-key="Shift+ArrowLeft"]')).to_have_class("shortcuts__keys is-pressed")
    # Probar una tecla no hace nada en la página.
    expect(window).to_be_visible()
