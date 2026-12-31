"""Los gráficos de los sprints en un navegador de verdad: leerlos con el mouse y el teclado, y la
accesibilidad en los dos temas (docs/11, 41.1 sexies)."""

import pytest

from src.ticketnode.extensions import db
from src.ticketnode.models import Proyecto
from src.ticketnode.seeds.demo_projects_data import PORTAL
from tests import test_browser, test_browser_gantt
from tests.test_browser import (
    enter,
    expect,
    horizontal_overflow,
    inspect,
    open_page,
    visit,
)

browser = test_browser.browser
live_server = test_browser.live_server
plan = test_browser_gantt.plan


@pytest.fixture()
def visitor(app, plan, live_server, browser):
    problems = []

    with app.app_context():
        project = db.session.scalar(db.select(Proyecto).where(Proyecto.nombre == PORTAL.name))
        url = f"/projects/{project.public_id}"

    def go(path, *, width=1280):
        page, seen = open_page(browser, live_server)
        problems.append(seen)
        page.set_viewport_size({"width": width, "height": 1500})
        enter(page, PORTAL.lead)
        visit(page, url + path)

        return page

    yield go

    assert [error for seen in problems for error in seen.errors] == []


def chart(page, title):
    return page.locator(".sprint-chart").filter(has=page.get_by_role("heading", name=title))


def test_the_mouse_reads_the_nearest_point(visitor):
    page = visitor("/sprints/3")
    card = chart(page, "Lo que falta")
    plot, tip = card.locator(".sprint-chart__plot"), card.locator(".sprint-chart__tip")
    box = plot.bounding_box()

    expect(tip).to_be_hidden()
    plot.hover(position={"x": 2, "y": 50})
    expect(tip).to_contain_text("Al iniciar")
    expect(tip).to_contain_text("16 Falta")

    # En la otra orilla, la lectura se abre hacia adentro.
    plot.hover(position={"x": box["width"] - 2, "y": 50})
    expect(tip).to_contain_text("0 Falta")
    end = tip.bounding_box()
    assert end["x"] + end["width"] <= box["x"] + box["width"] + 1

    page.mouse.move(5, 5)
    expect(tip).to_be_hidden()


def test_the_arrows_read_it_too(visitor):
    page = visitor("/metrics")
    card = chart(page, "Velocidad del equipo")
    plot, tip = card.locator(".sprint-chart__plot"), card.locator(".sprint-chart__tip")

    plot.press("ArrowLeft")
    expect(tip).to_contain_text("Sprint 4")
    expect(tip).to_contain_text("7 Terminado")
    assert card.locator(".sprint-chart__column.is-on").get_attribute("data-place") == "3"
    plot.press("Home")
    expect(tip).to_contain_text("Sprint 1")
    plot.press("Escape")
    expect(tip).to_be_hidden()


@pytest.mark.parametrize("path", ["/metrics", "/sprints/6"])
def test_it_is_accessible_in_both_themes_and_on_a_phone(visitor, path):
    for width in (1280, 390):
        page = visitor(path, width=width)
        # Solo los del contenido: en el celular, el buscador de la barra superior también es uno.
        page.evaluate("document.querySelectorAll('main details').forEach((d) => { d.open = true; })")

        assert inspect(page) == {}, (path, width)
        assert not horizontal_overflow(page)
        # Los textos no se achican con el ancho.
        size = page.locator(".sprint-chart__text").first.evaluate("(n) => n.getBoundingClientRect().height")
        assert size >= 12
