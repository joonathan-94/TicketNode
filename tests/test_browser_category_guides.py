"""La guía de la categoría en un navegador de verdad: precarga sin pisar lo escrito."""

import pytest

from src.ticketnode.extensions import db
from src.ticketnode.models import Categoria
from src.ticketnode.seeds.demo_guides import DEMO_GUIDES, seed_demo_guides
from tests import test_browser
from tests.demo_data import DEMO_PASSWORD
from tests.test_browser import expect, inspect, open_page, sign_in
from tests.test_pages_smoke import ROLE_USERS

browser = test_browser.browser
live_server = test_browser.live_server


@pytest.fixture()
def form(app, seeded, live_server, browser):
    with app.app_context():
        seed_demo_guides()
        ids = dict(db.session.execute(db.select(Categoria.nombre, Categoria.id)).all())

    def go(width=1280, **media):
        page, problems = open_page(browser, live_server)
        page.set_viewport_size({"width": width, "height": 844})
        page.emulate_media(**media)
        sign_in(page, ROLE_USERS["SOLICITANTE"], DEMO_PASSWORD)
        page.goto("/tickets/new")
        page.problems = problems
        page.choose = lambda name: page.select_option("#categoria", str(ids[name]))

        return page

    return go


def test_the_guide_fills_an_empty_description_and_never_replaces_what_was_written(form):
    page = form()
    field = page.locator("#descripcion")
    box = page.locator("[data-category-guides]")

    expect(box).to_be_hidden()
    page.choose("Impresoras")
    expect(field).to_have_value(DEMO_GUIDES["Impresoras"])
    # Sin tocarla, cambiar de categoría cambia la guía.
    page.choose("Redes")
    expect(field).to_have_value(DEMO_GUIDES["Redes"])

    field.fill("No tengo internet desde las nueve.")
    page.choose("Correo")
    expect(field).to_have_value("No tengo internet desde las nueve.")
    expect(box.get_by_text("¿Qué no puedes hacer")).to_be_visible()
    expect(box.locator("[data-guide]:visible")).to_have_count(1)
    assert page.problems.errors == []


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("width", [1280, 390])
def test_the_form_with_a_guide_passes_the_checks(form, width, scheme):
    page = form(width, color_scheme=scheme, reduced_motion="reduce")
    page.fill("#descripcion", "Algo ya escrito")
    page.choose("Impresoras")

    expect(page.locator("[data-guide]:visible")).to_have_count(1)
    assert {key: value for key, value in inspect(page).items() if value} == {}
