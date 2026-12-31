"""Guías y runbooks en un navegador de verdad: la plantilla, el código y el botón de copiar."""

import pytest

from src.ticketnode.extensions import db
from src.ticketnode.models import Article
from tests import test_browser
from tests.demo_data import DEMO_PASSWORD
from tests.test_browser import expect, inspect, open_page, sign_in
from tests.test_pages_smoke import ROLE_USERS

browser = test_browser.browser
live_server = test_browser.live_server


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("width", [1280, 390])
def test_writing_and_reading_a_runbook(app, seeded, live_server, browser, width, scheme):
    page, problems = open_page(browser, live_server)
    page.set_viewport_size({"width": width, "height": 844})
    page.emulate_media(color_scheme=scheme, reduced_motion="reduce")
    sign_in(page, ROLE_USERS["SUPERVISOR"], DEMO_PASSWORD)

    page.goto("/knowledge/new")
    origin = page.url.removesuffix("/knowledge/new")
    page.context.grant_permissions(["clipboard-read", "clipboard-write"], origin=origin)
    page.get_by_label("Tipo").select_option("RUNBOOK")
    content = page.locator("#contenido")
    expect(content).to_have_value(test_browser.re.compile("## Síntomas"))
    content.fill(content.input_value() + "\n```\nipconfig /all\n```")
    # Con texto propio, cambiar de tipo no pisa nada.
    page.get_by_label("Tipo").select_option("GUIA")
    assert "ipconfig" in content.input_value()
    page.get_by_label("Tipo").select_option("RUNBOOK")
    page.get_by_text("Plantillas de guía y de runbook").click()
    assert {key: value for key, value in inspect(page).items() if value} == {}

    page.get_by_label("Título").fill("Sin red en el puesto")
    page.get_by_label("Categoría").select_option(index=1)
    page.get_by_role("button", name="Publicar").click()
    expect(page.get_by_role("heading", name="Verificación")).to_be_visible()
    page.get_by_role("button", name="Copiar").click()
    expect(page.get_by_role("button", name="Copiado")).to_be_visible()
    assert page.evaluate("navigator.clipboard.readText()") == "ipconfig /all"
    assert {key: value for key, value in inspect(page).items() if value} == {}
    assert problems.errors == []

    with app.app_context():
        assert db.session.scalar(db.select(Article.tipo)) == "RUNBOOK"
