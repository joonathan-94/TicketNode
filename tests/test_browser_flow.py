"""Las métricas de flujo en un navegador de verdad: leer las franjas y las columnas, y la
accesibilidad en los dos temas y en el celular (docs/11, 41.1 octies)."""

import pytest
from sqlalchemy import func

from src.ticketnode.extensions import db
from src.ticketnode.models import Proyecto, Tarea
from src.ticketnode.seeds.demo_projects_data import NETWORK, PORTAL
from tests import test_browser, test_browser_gantt
from tests.test_browser import (
    enter,
    expect,
    horizontal_overflow,
    inspect,
    open_page,
    visit,
)
from tests.test_browser_metrics import chart

browser = test_browser.browser
live_server = test_browser.live_server
plan = test_browser_gantt.plan


@pytest.fixture()
def visitor(app, plan, live_server, browser):
    problems = []

    def go(item, path="/flow", *, width=1280):
        with app.app_context():
            project = db.session.scalar(db.select(Proyecto).where(Proyecto.nombre == item.name))
            url = f"/projects/{project.public_id}{path}"

        page, seen = open_page(browser, live_server)
        problems.append(seen)
        page.set_viewport_size({"width": width, "height": 1500})
        enter(page, item.lead)
        visit(page, url)

        return page

    yield go

    assert [error for seen in problems for error in seen.errors] == []


def test_the_stages_and_the_times_are_read_with_the_mouse_and_the_keyboard(app, visitor):
    page = visitor(NETWORK)

    # Las que se repiten y ya se hicieron se suman a las 14 de siempre; dependen del día.
    with app.app_context():
        repeated = db.session.scalar(
            db.select(func.count(Tarea.fecha_fin_real)).where(Tarea.recurrente_id.is_not(None))
        )

    stages = chart(page, "Cuántas hay en cada etapa")
    plot, tip = stages.locator(".sprint-chart__plot"), stages.locator(".sprint-chart__tip")

    expect(tip).to_be_hidden()
    plot.press("End")
    expect(tip).to_contain_text("3 En curso")
    expect(tip).to_contain_text(f"{14 + repeated} Hechas en el período")
    plot.hover(position={"x": 2, "y": 60})
    expect(tip).to_contain_text("0 Hechas en el período")

    times = chart(page, "Cuánto tardan en hacerse")
    plot, tip = times.locator(".sprint-chart__plot"), times.locator(".sprint-chart__tip")
    plot.press("Home")
    expect(tip).to_contain_text("1 día")
    expect(tip).to_contain_text("2 tareas")
    # La columna que se lee es la única que no se atenúa.
    assert times.locator("[data-place].is-on").get_attribute("data-place") == "0"
    plot.press("Escape")
    expect(tip).to_be_hidden()


def test_a_scrum_project_goes_from_the_sprints_to_the_flow_and_changes_the_period(visitor):
    page = visitor(PORTAL, "/metrics")
    page.get_by_role("link", name="Flujo", exact=True).click()
    expect(page.get_by_role("heading", name="Cuántas hay en cada etapa")).to_be_visible()
    page.get_by_role("link", name="30 días").click()
    expect(page.get_by_role("link", name="30 días")).to_have_attribute("aria-current", "page")


@pytest.mark.parametrize("item", [NETWORK, PORTAL], ids=["kanban", "scrum"])
def test_it_is_accessible_in_both_themes_and_on_a_phone(visitor, item):
    for width in (1280, 390):
        page = visitor(item, width=width)
        page.evaluate("document.querySelectorAll('main details').forEach((d) => { d.open = true; })")

        assert inspect(page) == {}, width
        assert not horizontal_overflow(page)
