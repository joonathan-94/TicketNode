"""El backlog en un navegador de verdad: arrastrar, los botones, los modales y la accesibilidad en
los dos temas (docs/11, 41.1 quinquies)."""

import pytest

from src.ticketnode.extensions import db
from src.ticketnode.models import Proyecto, Sprint, Tarea
from src.ticketnode.seeds.demo_projects_data import INVENTORY
from tests import test_browser, test_browser_gantt
from tests.test_browser import (
    enter,
    expect,
    horizontal_overflow,
    inspect,
    open_page,
    visit,
)
from tests.test_browser_views import stays

browser = test_browser.browser
live_server = test_browser.live_server
# Carga los proyectos de demostración.
plan = test_browser_gantt.plan

SEARCH_OUT = "Como bodeguero, quiero registrar una salida con su destino"
TABLET = "Usar la tableta para inventariar en terreno"
REPORT = "Informe de movimientos por producto"


@pytest.fixture()
def visitor(app, plan, live_server, browser):
    """Abre el backlog de la bodega como su Responsable y, al final, exige que nada fallara."""
    problems = []

    with app.app_context():
        project = db.session.scalar(db.select(Proyecto).where(Proyecto.nombre == INVENTORY.name))
        url = f"/projects/{project.public_id}"

    def go(path="/backlog", *, width=1280, height=1600):
        page, seen = open_page(browser, live_server)
        problems.append(seen)
        page.set_viewport_size({"width": width, "height": height})
        enter(page, INVENTORY.lead)
        visit(page, url + path)

        return page

    go.url = url

    yield go

    assert [error for seen in problems for error in seen.errors] == []


def section(page, name):
    return page.locator(".backlog-section").filter(
        has=page.get_by_role("heading", name=name, exact=True)
    )


def row(page, title):
    return page.locator(".backlog-row").filter(has_text=title)


def titles(place) -> list[str]:
    return place.locator("[data-open-task]").all_inner_texts()


def saved_sprint(app, title) -> str | None:
    with app.app_context():
        task = db.session.scalar(db.select(Tarea).where(Tarea.titulo == title))

        return None if task.sprint is None else task.sprint.nombre


def test_dragging_moves_between_sprints_and_can_be_undone(app, visitor):
    page = visitor()
    target = section(page, "Sprint 3")
    before = titles(target)

    with stays(page):
        row(page, SEARCH_OUT).drag_to(row(page, TABLET), target_position={"x": 300, "y": 4})
        expect(page.locator(".wd-toast")).to_contain_text("pasó a «Sprint 3»")
        assert titles(target) == [SEARCH_OUT, *before]
        assert saved_sprint(app, SEARCH_OUT) == "Sprint 3"

        page.get_by_role("button", name="Deshacer").click()
        expect(section(page, "Sprint 2")).to_contain_text(SEARCH_OUT)

    assert saved_sprint(app, SEARCH_OUT) == "Sprint 2"


def test_dragging_orders_and_what_was_not_saved_goes_back(visitor):
    page = visitor()
    waiting = section(page, "Backlog")
    before = titles(waiting)
    assert len(before) >= 2
    last = page.locator(".backlog-section").last.locator(".backlog-row").last

    page.route("**/backlog", lambda route: route.abort("aborted") if route.request.method == "POST" else route.fallback())
    last.drag_to(waiting.locator(".backlog-row").first, target_position={"x": 300, "y": 4})
    expect(page.locator(".wd-toast")).to_contain_text("No hay conexión con TicketNode")
    assert titles(waiting) == before

    page.unroute("**/backlog")

    with stays(page), page.expect_response(lambda r: r.request.method == "POST"):
        last.drag_to(waiting.locator(".backlog-row").first, target_position={"x": 300, "y": 4})

    expect(page.locator("[data-live]")).not_to_have_attribute("aria-busy", "true")
    visit(page, visitor.url + "/backlog")
    assert titles(waiting) == [before[-1], *before[:-1]]


def test_the_keyboard_orders_and_keeps_its_place(visitor):
    page = visitor()
    waiting = section(page, "Backlog")
    before = titles(waiting)
    down = waiting.locator(".backlog-row").first.get_by_role("button", name="Bajar")

    with stays(page):
        down.focus()
        page.keyboard.press("Enter")
        expect(waiting.locator(".backlog-row").nth(1)).to_contain_text(before[0])

        # El foco sigue en la misma tarea.
        focused = page.evaluate("document.activeElement.closest('.backlog-row')?.dataset.task")
        assert focused == waiting.locator(".backlog-row").nth(1).get_attribute("data-task")


def test_closing_and_starting_from_their_modals(app, visitor):
    page = visitor()
    dialog = page.locator("dialog.confirm-modal")

    page.get_by_role("link", name="Cerrar sprint").click()
    expect(dialog).to_contain_text("¿A dónde pasa lo que quedó sin terminar?")
    dialog.get_by_role("button", name="Cerrar sprint").click()
    expect(page.locator(".toast-region, .alert").first).to_be_visible()
    expect(section(page, "Sprint 2")).to_have_count(0)
    expect(section(page, "Sprint 3")).to_contain_text(SEARCH_OUT)

    page.get_by_role("link", name="Iniciar sprint").click()
    expect(dialog).to_contain_text("Se comprometen")
    dialog.get_by_role("button", name="Iniciar sprint").click()
    expect(section(page, "Sprint 3")).to_contain_text("Activo")

    with app.app_context():
        ours = db.select(Sprint).join(Sprint.proyecto).where(Proyecto.nombre == INVENTORY.name)
        states = {s.nombre: s.estado for s in db.session.scalars(ours)}

    assert states == {"Sprint 1": "CERRADO", "Sprint 2": "CERRADO", "Sprint 3": "ACTIVO"}


def test_a_title_and_enter_add_a_task_to_the_sprint(app, visitor):
    page = visitor()
    place = section(page, "Sprint 3")

    with stays(page):
        place.get_by_placeholder("Escribe el título").fill("Imprimir las etiquetas")
        page.keyboard.press("Enter")
        expect(row(page, "Imprimir las etiquetas")).to_be_visible()

    assert titles(place)[-1] == "Imprimir las etiquetas"
    assert saved_sprint(app, "Imprimir las etiquetas") == "Sprint 3"


@pytest.mark.parametrize("width", [1280, 390])
def test_the_points_line_up_whatever_buttons_each_row_has(visitor, width):
    page = visitor(width=width)
    edges = page.locator(".backlog-row__points").evaluate_all(
        "(all) => all.map((points) => Math.round(points.getBoundingClientRect().right))"
    )

    assert len(edges) > 4 and len(set(edges)) == 1, edges


@pytest.mark.parametrize("width", [1280, 390])
def test_it_passes_the_checks(visitor, width):
    page = visitor(width=width)
    results = {}

    def check(name):
        results[name] = inspect(page) | {"desborde": horizontal_overflow(page)}

    check("backlog")
    page.locator(".backlog-closed summary").click()
    check("sprints cerrados")

    for name in ("Nuevo sprint", "Cerrar sprint"):
        page.get_by_role("link", name=name).first.click()
        expect(page.locator("dialog.confirm-modal")).to_be_visible()
        check(name)
        page.keyboard.press("Escape")

    for path in ("/backlog?q=nadaigual", "/sprints/1", "/sprints/2", "/table?agrupar=sprint&col=sprint"):
        visit(page, visitor.url + path)
        check(path)

    bad = {name: {k: v for k, v in found.items() if v} for name, found in results.items()}
    assert "\n".join(f"{n}: {f}" for n, f in bad.items() if f) == ""
