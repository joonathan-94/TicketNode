"""El buscador superior en un navegador de verdad, en escritorio y celular, claro y oscuro."""

import pytest

from tests import test_browser
from tests.demo_data import DEMO_PASSWORD
from tests.test_browser import expect, inspect, open_page, sign_in
from tests.test_pages_smoke import ROLE_USERS

browser = test_browser.browser
live_server = test_browser.live_server


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("width", [1280, 390])
def test_the_top_search_opens_the_grouped_results(seeded, live_server, browser, width, scheme):
    page, problems = open_page(browser, live_server)
    page.set_viewport_size({"width": width, "height": 844})
    page.emulate_media(color_scheme=scheme, reduced_motion="reduce")
    sign_in(page, ROLE_USERS["TECNICO"], DEMO_PASSWORD)

    if width < 768:
        page.click(".topbar-search summary")

    field = page.locator("#mobile-search" if width < 768 else "#topbar-search")
    field.fill("impresora")
    field.press("Enter")

    expect(page.locator("#search-tickets")).to_be_visible()
    assert {key: value for key, value in inspect(page).items() if value} == {}
    assert problems.errors == []
