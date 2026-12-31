"""Las respuestas predefinidas en un navegador de verdad: elegir, buscar y el celular."""

import os

import pytest

from src.ticketnode.seeds.demo_replies import seed_demo_replies
from tests import test_browser
from tests.demo_data import DEMO_PASSWORD
from tests.test_browser import expect, inspect, open_page, sign_in
from tests.test_browser_motion import finish
from tests.test_pages_smoke import ROLE_USERS

browser = test_browser.browser
live_server = test_browser.live_server


@pytest.fixture()
def composer(app, seeded, live_server, browser):
    with app.app_context():
        seed_demo_replies()

    def go(width=1280, **media):
        page, problems = open_page(browser, live_server)
        page.set_viewport_size({"width": width, "height": 844})
        page.emulate_media(**media)
        sign_in(page, ROLE_USERS["TECNICO"], DEMO_PASSWORD)
        page.goto("/tickets/1")
        page.problems = problems

        return page

    return go


def test_choosing_a_reply_writes_it_without_publishing(composer):
    page = composer()
    field = page.locator("#contenido")
    menu = page.locator("[data-replies]")

    field.fill("Ya lo revisé.")
    menu.locator("summary").click()
    menu.get_by_role("link", name="Reiniciar y probar").click()

    expect(menu).not_to_have_attribute("open", "")
    expect(field).to_be_focused()
    value = field.input_value()
    assert value.startswith("Ya lo revisé.\n\nHola ") and "{solicitante}" not in value

    # Buscar sin tildes y elegir con Enter no envía el formulario.
    field.fill("")
    menu.locator("summary").click()
    search = menu.get_by_label("Buscar una respuesta")
    search.fill("solucion")
    expect(menu.locator(".replies__item:visible")).to_have_count(1)
    search.press("Enter")
    expect(field).to_have_value(page.locator("[data-reply*='Aplicamos']").get_attribute("data-reply"))
    assert page.url.endswith("/tickets/1")
    assert page.problems.errors == []


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("width", [1280, 390, 320])
def test_the_open_list_is_accessible(composer, width, scheme):
    page = composer(width, color_scheme=scheme, reduced_motion="reduce")
    page.locator("[data-replies] summary").click()
    panel = page.locator(".replies__panel")

    expect(panel).to_be_visible()
    finish(page)

    if width < 576:
        box = panel.bounding_box()
        assert (round(box["x"]), round(box["width"]), round(box["y"] + box["height"])) == (0, width, 844)

    if os.environ.get("SHOTS"):
        page.screenshot(path=f"{os.environ['SHOTS']}/replies-{width}-{scheme}.png")

    found = inspect(page)
    # Lo que la lista abierta tapa no se puede tocar: de los objetivos pequeños cuentan los suyos.
    found["small"] = [item for item in found.get("small") or [] if "replies" in item]

    assert {key: value for key, value in found.items() if value} == {}
