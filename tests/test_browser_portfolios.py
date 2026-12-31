"""Los portafolios y su hoja de ruta en un navegador de verdad: los dos temas y tres anchos. Las reglas
están en `test_portfolios.py`, `test_roadmap.py` y `test_portfolio_screens.py`."""

from itertools import pairwise

import pytest

from src.ticketnode.extensions import db
from src.ticketnode.models import Portafolio, Proyecto
from src.ticketnode.seeds import seed_demo_projects
from src.ticketnode.seeds.demo_portfolios import DEMO_PORTFOLIOS
from src.ticketnode.seeds.demo_projects_data import NETWORK, RENEWAL
from tests import test_browser
from tests.test_browser import expect, horizontal_overflow, inspect
from tests.test_portfolios import day

browser = test_browser.browser
live_server = test_browser.live_server


@pytest.fixture()
def number(app, seeded):
    with app.app_context():
        seed_demo_projects()
        # Uno que se pasa de su término y otro cancelado: todos los trazos del dibujo.
        change(NETWORK.name, fecha_inicio=day(-30), fecha_fin=day(-4))
        change(RENEWAL.name, estado="CANCELADO", motivo_cancelacion="Sin presupuesto", fecha_fin_real=day(0))
        db.session.commit()

        return db.session.scalar(
            db.select(Portafolio.id).where(Portafolio.nombre == DEMO_PORTFOLIOS[0].name)
        )


def change(name, **values):
    db.session.execute(db.update(Proyecto).where(Proyecto.nombre == name).values(**values))


@pytest.fixture()
def page(number, live_server, browser):
    page, problems = test_browser.open_page(browser, live_server)
    page.set_default_timeout(10_000)
    test_browser.enter(page, "marcela.rojas")

    yield page

    assert problems.errors == []


def test_making_one_and_seeing_its_roadmap(page):
    page.goto("/projects")
    page.get_by_role("link", name="Portafolios").click()
    page.get_by_role("link", name="Nuevo portafolio").click()
    page.get_by_label("Nombre").fill("Infraestructura")
    page.get_by_label("Filtrar la lista").fill("red y el wifi")
    options = page.locator("[data-checklist-item]:visible")
    expect(options).to_have_count(1)
    options.get_by_role("checkbox").check()
    assert inspect(page) == {}
    page.get_by_role("button", name="Crear portafolio").click()

    roadmap = page.get_by_role("region", name="Hoja de ruta")
    expect(roadmap.locator(".roadmap__lane")).to_have_count(1)
    expect(roadmap.get_by_role("img")).to_have_accessible_name(
        page.locator(".roadmap__lane").get_attribute("aria-label")
    )
    roadmap.get_by_role("link", name="Próximos 3 meses").click()
    expect(page.get_by_role("link", name="Próximos 3 meses")).to_have_attribute("aria-current", "true")


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_it_reads_well_at_every_width(page, number, scheme):
    page.emulate_media(color_scheme=scheme)

    for path in ("/projects/portfolios", f"/projects/portfolios/{number}", f"/projects/portfolios/{number}/edit"):
        for width in (360, 800, 1366):
            page.set_viewport_size({"width": width, "height": 800})
            test_browser.visit(page, path)
            assert (inspect(page), horizontal_overflow(page)) == ({}, []), (path, width)


def box(locator) -> dict:
    return locator.evaluate("(e) => { const r = e.getBoundingClientRect(); return {left: r.left, right: r.right}; }")


@pytest.mark.parametrize("width", [360, 1366])
def test_the_drawing_lines_up(page, number, width):
    """Las barras, los meses y la línea de hoy usan la misma escala en todas las filas."""
    page.set_viewport_size({"width": width, "height": 800})
    page.goto(f"/projects/portfolios/{number}")
    lanes = page.locator(".roadmap__lane")
    assert lanes.count() == 3
    axis = box(page.locator(".roadmap__axis > .roadmap__grid").first)

    for index in range(3):
        assert box(lanes.nth(index).locator("> .roadmap__grid").first) == pytest.approx(axis, abs=1)

    late = lanes.filter(has=page.locator(".roadmap__tail"))
    expect(late).to_have_count(1)
    bar, tail = box(late.locator(".roadmap__bar")), box(late.locator(".roadmap__tail"))
    # Lo que se pasa empieza donde termina la barra.
    assert tail["left"] == pytest.approx(bar["right"], abs=2)
    assert box(late.locator(".roadmap__done"))["right"] <= bar["right"] + 1

    # Uno cancelado no muestra avance.
    off = page.locator(".roadmap__lane--off")
    expect(off).to_have_count(1)
    expect(off.locator(".roadmap__done")).to_have_count(0)

    # Los textos de los meses no se pisan.
    texts = [box(item) for item in page.locator(".roadmap__text").all()]
    assert all(a["right"] < b["left"] for a, b in pairwise(texts))


def test_a_bar_that_began_before_is_cut(page, number):
    page.goto(f"/projects/portfolios/{number}?periodo=3")
    lane = page.locator(".roadmap__lane").first
    # `overflow` del dibujo de dentro: lo que se sale no tapa los nombres.
    assert lane.locator("> svg").first.evaluate("(e) => getComputedStyle(e).overflow") == "hidden"
    assert horizontal_overflow(page) == []


def test_the_roadmap_does_not_need_javascript(number, live_server, browser):
    context = browser.new_context(base_url=live_server.url, java_script_enabled=False)
    page = context.new_page()
    test_browser.enter(page, "marcela.rojas")
    page.goto(f"/projects/portfolios/{number}")
    expect(page.locator(".roadmap__bar")).to_have_count(3)
    context.close()
