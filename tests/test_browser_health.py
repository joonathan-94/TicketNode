"""La salud, el panel y el informe en un navegador de verdad: los dos temas, el celular y la impresión.
Las reglas están en `test_project_health.py`, `test_project_status.py` y `test_project_overview.py`."""

import pytest

from src.ticketnode.extensions import db
from src.ticketnode.models import Proyecto
from src.ticketnode.seeds import seed_demo_projects
from src.ticketnode.seeds.demo_projects_data import RENEWAL
from tests import test_browser
from tests.test_browser import expect, horizontal_overflow, inspect

browser = test_browser.browser
live_server = test_browser.live_server


@pytest.fixture()
def number(app, seeded):
    with app.app_context():
        seed_demo_projects()

        return db.session.scalar(
            db.select(Proyecto.public_id).where(Proyecto.nombre == RENEWAL.name)
        )


@pytest.fixture()
def page(number, live_server, browser):
    page, problems = test_browser.open_page(browser, live_server)
    page.set_default_timeout(10_000)
    test_browser.enter(page, "marcela.rojas")

    yield page

    assert problems.errors == []


def test_telling_how_it_goes_from_the_project(page, number):
    page.goto(f"/projects/{number}")
    page.get_by_role("link", name="Contar cómo va").click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_label("Atrasado").check()
    dialog.get_by_label("Qué está pasando").fill("El proveedor no llegó.")
    assert inspect(page) == {}
    dialog.get_by_role("button", name="Publicar").click()

    health = page.get_by_role("region", name="Cómo va")
    expect(health).to_contain_text("El proveedor no llegó.")
    health.get_by_role("link", name="Ver todas las actualizaciones").click()
    expect(page.locator(".status-updates > li").first).to_contain_text("El proveedor no llegó.")
    assert (inspect(page), horizontal_overflow(page)) == ({}, [])


def test_from_the_panel_to_the_tasks_that_are_late(page):
    page.goto("/projects")
    page.get_by_role("link", name="Panel").click()
    expect(page.get_by_role("heading", level=1)).to_have_text("Panel de proyectos")
    page.get_by_text("De dónde sale el color").click()
    expect(page.get_by_text("Solo se calcula en los proyectos en curso.")).to_be_visible()

    page.get_by_role("link", name="Con tareas vencidas").click()
    page.locator("tbody").get_by_role("link", name=" vencida").first.click()
    # Bajo la fase que la contiene.
    expect(page.locator("tr[data-task]").nth(1)).to_contain_text("Atrasada")


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_it_reads_well_at_every_width(page, number, scheme):
    page.emulate_media(color_scheme=scheme)

    for path in ("/projects/overview", f"/projects/{number}/report"):
        for width in (360, 1000):
            page.set_viewport_size({"width": width, "height": 800})
            test_browser.visit(page, path)
            assert (inspect(page), horizontal_overflow(page)) == ({}, []), (path, width)


def test_only_the_sheet_is_printed_and_always_light(page, number):
    page.emulate_media(color_scheme="dark")
    page.goto(f"/projects/{number}/report")
    page.evaluate("window.print = () => { document.body.dataset.printed = 'si'; }")
    page.get_by_role("button", name="Imprimir").click()
    expect(page.locator("body[data-printed]")).to_have_count(1)

    text_color = "getComputedStyle(document.querySelector('.report h1')).color"
    on_screen = page.evaluate(text_color)
    page.emulate_media(color_scheme="dark", media="print")

    for selector in (".app-sidebar", ".app-topbar", ".report-tools"):
        expect(page.locator(selector).first).to_be_hidden()

    expect(page.locator(".report")).to_be_visible()
    # En una hoja más angosta que una tablet, las tablas siguen siendo tablas.
    page.set_viewport_size({"width": 700, "height": 900})
    expect(page.locator(".report thead").first).to_have_css("display", "table-header-group")
    # El texto claro del tema oscuro no se leería en el papel.
    assert page.evaluate(text_color) == "rgb(38, 45, 56)" != on_screen


def test_downloading_what_the_list_shows(page, number):
    page.goto(f"/projects/{number}/list?estado=sin-terminar")
    page.get_by_text("Exportar", exact=True).click()

    with page.expect_download() as download:
        page.get_by_role("link", name="CSV").click()

    assert download.value.suggested_filename.startswith(f"ticketnode-P-{number}-tareas-")
