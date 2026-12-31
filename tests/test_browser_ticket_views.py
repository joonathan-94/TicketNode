"""Guardar una vista de tickets en un navegador de verdad: escritorio y celular, claro y oscuro."""

import pytest

from tests import test_browser
from tests.demo_data import DEMO_PASSWORD
from tests.test_browser import expect, inspect, open_page, sign_in
from tests.test_pages_smoke import ROLE_USERS

browser = test_browser.browser
live_server = test_browser.live_server


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("width", [1280, 390])
def test_a_view_is_saved_from_the_list(seeded, live_server, browser, width, scheme):
    page, problems = open_page(browser, live_server)
    page.set_viewport_size({"width": width, "height": 844})
    page.emulate_media(color_scheme=scheme, reduced_motion="reduce")
    sign_in(page, ROLE_USERS["TECNICO"], DEMO_PASSWORD)
    page.goto("/tickets?q=impresora")

    page.click(".saved-views summary")
    page.get_by_role("link", name="Guardar como vista nueva").click()
    page.get_by_label("Nombre").fill("Impresoras")
    page.get_by_role("button", name="Guardar").click()

    summary = page.locator(".saved-views summary")
    expect(summary).to_contain_text("Impresoras")
    page.click(".saved-views summary")
    expect(page.locator(".saved-views__list")).to_be_visible()
    box = page.locator(".saved-views__list").bounding_box()
    assert box["x"] >= 0 and box["x"] + box["width"] <= width
    assert {key: value for key, value in inspect(page).items() if value} == {}

    if width >= 992:
        expect(page.locator(".sidebar-views")).to_contain_text("Impresoras")

    assert problems.errors == []
