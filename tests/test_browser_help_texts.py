"""Los textos de la ayuda en un navegador de verdad: cambiarlos y verlos en el panel «?»."""

import re

import pytest

from tests import test_browser
from tests.test_browser import expect, inspect, open_page, sign_in_as

browser = test_browser.browser
live_server = test_browser.live_server


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("width", [1280, 390])
def test_the_administrator_rewrites_a_tip_and_the_panel_shows_it(
    seeded, live_server, browser, make_user, width, scheme
):
    page, problems = open_page(browser, live_server)
    page.set_default_timeout(8000)
    page.set_viewport_size({"width": width, "height": 844})
    page.emulate_media(color_scheme=scheme, reduced_motion="reduce")
    sign_in_as(page, "ADMINISTRADOR", make_user)

    def clean():
        assert {key: value for key, value in inspect(page).items() if value} == {}
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")

    page.goto("/admin/help?tema=tickets")
    clean()
    page.get_by_role("link", name=re.compile("^Editar.*Por número o por palabra")).click()
    page.get_by_label("Título").fill("Busca por la sede")
    clean()
    page.get_by_role("button", name="Guardar cambios").click()
    # Vuelve al tema abierto, con lo que cambió a la vista.
    expect(page.get_by_text("Texto propio")).to_be_visible()
    page.get_by_role("link", name=re.compile("^Historial.*Busca por la sede")).click()
    clean()

    page.goto("/tickets")
    page.locator("[data-help-open]").click()
    expect(page.locator("dialog.help-panel").get_by_text("Busca por la sede")).to_be_visible()
    assert problems.errors == []
