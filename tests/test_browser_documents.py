"""Los documentos y el registro de un proyecto en un navegador de verdad: los dos temas, tres anchos
y los botones del formato. Las reglas están en `test_project_documents.py` y `test_project_raid.py`."""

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
def url(app, seeded):
    with app.app_context():
        seed_demo_projects()

        number = db.session.scalar(
            db.select(Proyecto.public_id).where(Proyecto.nombre == RENEWAL.name)
        )

        return f"/projects/{number}"


@pytest.fixture()
def page(url, live_server, browser):
    page, problems = test_browser.open_page(browser, live_server)
    page.set_default_timeout(10_000)
    test_browser.enter(page, RENEWAL.lead)

    yield page

    assert problems.errors == []


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_it_reads_well_at_every_width(page, url, scheme):
    page.emulate_media(color_scheme=scheme)

    for path in (
        "/documents",
        "/documents?vista=archivados",
        "/documents/1",
        "/documents/2/versions/1",
        "/documents/1/edit",
        "/raid",
        "/raid?ver=cerrados",
        "/raid/1",
        "/raid/2/edit",
        "/raid/2/close",
        "/raid/new?tipo=DECISION",
    ):
        for width in (360, 800, 1366):
            page.set_viewport_size({"width": width, "height": 800})
            test_browser.visit(page, url + path)
            assert (inspect(page), horizontal_overflow(page)) == ({}, []), (path, width)


def test_the_buttons_write_the_marks(page, url):
    page.goto(f"{url}/documents/new")
    area = page.get_by_label("Contenido")
    bar = page.get_by_role("group", name="Formato del texto")
    area.fill("Uno\nDos\n\nTres")
    area.press("Control+A")
    bar.get_by_role("button", name="Pasos").click()
    expect(area).to_have_value("1. Uno\n2. Dos\n\n3. Tres")

    # Pasar a lista cambia el signo; pulsarlo otra vez lo quita.
    area.press("Control+A")
    bar.get_by_role("button", name="Lista").click()
    expect(area).to_have_value("- Uno\n- Dos\n\n- Tres")
    area.press("Control+A")
    bar.get_by_role("button", name="Lista").click()
    expect(area).to_have_value("Uno\nDos\n\nTres")
    area.press("Control+Z")
    expect(area).to_have_value("- Uno\n- Dos\n\n- Tres")

    area.fill("Uno dos")
    area.evaluate("(field) => field.setSelectionRange(4, 7)")
    bar.get_by_role("button", name="Negrita").click()
    expect(area).to_have_value("Uno **dos**")
    # Vale en la línea del cursor, sin elegir nada.
    bar.get_by_role("button", name="Título").click()
    expect(area).to_have_value("## Uno **dos**")

    page.get_by_label("Título", exact=False).first.fill("Prueba")
    page.get_by_role("button", name="Crear documento").click()
    expect(page.locator(".rich-text h2, .rich-text h3").first).to_have_text("Uno dos")


def test_archiving_asks_first(page, url):
    page.goto(f"{url}/documents/1")
    page.get_by_role("link", name="Archivar").click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_be_visible()
    dialog.get_by_role("button", name="Archivar").click()
    expect(page.get_by_role("link", name="Volver a usar")).to_be_visible()


def test_saving_without_changes_changes_nothing(page, url):
    for path in ("/raid/2/edit", "/raid/5/edit", "/documents/2/edit"):
        page.goto(url + path)
        page.get_by_role("button", name="Guardar", exact=True).click()
        expect(page.get_by_role("status").filter(has_text="No había cambios que guardar.")).to_be_visible()


def test_a_risk_that_happened_becomes_a_problem(page, url):
    page.goto(f"{url}/raid/2")
    page.get_by_role("link", name="Cerrar").first.click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_role("combobox").select_option(label="Ocurrió")
    dialog.get_by_role("textbox").fill("Se perdió una carpeta")
    dialog.get_by_role("button", name="Cerrar riesgo").click()
    page.get_by_role("link", name="Registrar el problema que dejó").click()
    expect(page.get_by_label("Detalle")).to_have_value("Se perdió una carpeta")


def test_it_does_not_need_javascript(url, live_server, browser):
    context = browser.new_context(base_url=live_server.url, java_script_enabled=False)
    page = context.new_page()
    test_browser.enter(page, RENEWAL.lead)
    page.goto(f"{url}/documents/new?tipo=ACTA")
    expect(page.locator(".format-bar")).to_be_hidden()
    page.get_by_label("Título", exact=False).first.fill("Reunión de cierre")
    page.get_by_role("button", name="Crear documento").click()
    expect(page.get_by_role("heading", name="Reunión de cierre")).to_be_visible()
    context.close()
