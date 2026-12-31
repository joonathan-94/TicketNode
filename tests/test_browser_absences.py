"""Las ausencias en un navegador de verdad: registrar, anular en el modal y el celular. Las reglas
están en `test_absences_service.py` y lo que muestra cada página, en `test_absences_screens.py`."""

import pytest

from src.ticketnode.seeds import seed_demo_absences
from tests import test_browser
from tests.test_absences_service import day
from tests.test_browser import expect, horizontal_overflow, inspect

browser = test_browser.browser
live_server = test_browser.live_server


@pytest.fixture()
def page(app, seeded, live_server, browser):
    with app.app_context():
        seed_demo_absences()

    page, problems = test_browser.open_page(browser, live_server)
    page.set_default_timeout(10_000)
    test_browser.enter(page, "marcela.rojas")

    yield page

    assert problems.errors == []


def row(page, name):
    return page.locator("tbody tr", has_text=name)


def test_registering_and_cancelling_without_leaving_the_list(page):
    page.goto("/absences/new")
    page.get_by_label("Persona").select_option(label="Pizarro, Valentina (valentina.pizarro)")
    page.get_by_label("Primer día").fill(str(day(60)))
    page.get_by_label("Jornada").select_option(label="Por la tarde")
    page.get_by_label("Motivo").select_option(label="Permiso")
    page.get_by_role("button", name="Registrar").click()

    # Avisa que sus tickets siguen asignados.
    expect(page.get_by_text("siguen asignados")).to_be_visible()
    mine = row(page, f"{day(60):%d-%m-%Y} por la tarde")
    expect(mine).to_contain_text("Medio día")

    mine.get_by_role("link", name="Anular").click()
    dialog = page.locator("dialog[open]")
    expect(dialog).to_contain_text("Valentina Pizarro")
    assert inspect(page) == {}
    dialog.get_by_role("link", name="Volver").click()
    expect(dialog).to_have_count(0)

    mine.get_by_role("link", name="Anular").click()
    dialog.get_by_role("button", name="Anular ausencia").click()
    expect(page.get_by_text("La ausencia fue anulada")).to_be_visible()
    expect(mine).to_have_count(0)


def test_it_reads_well_on_a_phone(page):
    page.set_viewport_size({"width": 360, "height": 800})

    for path in ("/absences", "/absences/new"):
        test_browser.visit(page, path)
        assert (inspect(page), horizontal_overflow(page)) == ({}, []), path

    test_browser.visit(page, "/absences")
    expect(row(page, "Felipe Araya")).to_contain_text("Reservado")
