"""La carga por semana en un navegador de verdad: los dos temas, el celular y el aviso al asignar. El
cálculo está en `test_workload_weekly.py` y las pantallas, en `test_workload_weekly_screens.py`."""

import re

import pytest

from src.ticketnode.seeds import seed_demo_absences, seed_demo_projects
from tests import test_browser
from tests.test_browser import expect, horizontal_overflow, inspect

browser = test_browser.browser
live_server = test_browser.live_server


@pytest.fixture()
def page(app, seeded, live_server, browser):
    with app.app_context():
        seed_demo_projects()
        seed_demo_absences()

    page, problems = test_browser.open_page(browser, live_server)
    page.set_default_timeout(10_000)
    test_browser.enter(page, "marcela.rojas")

    yield page

    assert problems.errors == []


def test_from_the_load_of_the_team_to_one_task(page):
    page.goto("/workload")
    page.get_by_role("link", name="Por semana").click()
    page.get_by_text("Es una estimación: cómo se calcula").click()
    expect(page.get_by_text("Cada ticket activo suma 2 horas")).to_be_visible()
    # Valentina falta una semana entera y le quedó trabajo en ella.
    expect(page.locator("tbody tr", has_text="Valentina Pizarro")).to_contain_text("h de trabajo")

    page.get_by_role("link", name="Diego Soto").click()
    expect(page.get_by_role("heading", level=1)).to_have_text("Diego Soto")
    page.get_by_role("link", name=re.compile(r"^T-\d+$")).first.click()
    expect(page).to_have_url(re.compile(r"/tasks/\d+"))


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_it_reads_well_at_every_width(page, scheme):
    page.emulate_media(color_scheme=scheme)

    for width in (360, 768, 1000):
        page.set_viewport_size({"width": width, "height": 800})
        test_browser.visit(page, "/workload/weekly")
        assert (inspect(page), horizontal_overflow(page)) == ({}, []), width
        # Ningún texto se sale de su celda.
        assert page.evaluate(
            "[...document.querySelectorAll('.week-load')].filter((el) => el.scrollWidth > el.clientWidth).length"
        ) == 0, width

        page.get_by_role("link", name="Diego Soto").click()
        page.wait_for_load_state()
        assert (inspect(page), horizontal_overflow(page)) == ({}, []), width
