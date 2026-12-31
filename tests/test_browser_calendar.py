"""El calendario en un navegador de verdad (docs/06, RN-208). Qué tareas entran y cómo se parten por
semana está en `test_calendar.py`."""

import re
from itertools import pairwise

import pytest

from src.ticketnode.extensions import db
from src.ticketnode.models import User
from src.ticketnode.projects.service import create_project
from src.ticketnode.tasks.service import create_task
from tests import test_browser, test_browser_gantt
from tests.test_browser import expect, horizontal_overflow, inspect

browser = test_browser.browser
live_server = test_browser.live_server
plan = test_browser_gantt.plan

# Cinco tareas los mismos días y una de tres semanas: el mes no alcanza a mostrarlas todas.
BUSY = [(f"Cambiar el equipo {number}", "2026-11-10", "2026-11-12") for number in range(1, 6)]
LONG = ("Migrar los datos", "2026-11-05", "2026-11-24")
MONTH = "/calendar?fecha=2026-11-20"


@pytest.fixture()
def busy(app, plan):
    """Un proyecto con un mes lleno. Devuelve su número."""
    with app.app_context():
        lead = db.session.scalar(db.select(User).where(User.username == "marcela.rojas"))
        project = create_project(
            {"nombre": "Mudanza de la oficina", "metodologia": "CLASICO"}, actor=lead, member_ids=[]
        )

        for title, start, end in (LONG, *BUSY):
            create_task(
                project,
                {"titulo": title, "fecha_inicio": start, "fecha_fin": end},
                actor=lead,
                assignee_ids=[lead.id],
            )

        db.session.commit()

        return project.public_id


@pytest.fixture()
def visitor(busy, live_server, browser):
    problems = []

    def go(path=MONTH, *, width=1280, height=1000):
        page, seen = test_browser.open_page(browser, live_server)
        page.set_default_timeout(10_000)
        problems.append(seen)
        page.set_viewport_size({"width": width, "height": height})
        test_browser.enter(page, "marcela.rojas")
        test_browser.visit(page, path)

        return page

    yield go

    assert [error for seen in problems for error in seen.errors] == []


def bars(page, title=""):
    return page.locator(".cal-bar:visible", has_text=title)


def boxes(page) -> list[dict]:
    """Dónde quedó cada barra a la vista y los días de su semana que ocupa."""
    return page.evaluate(
        """() => [...document.querySelectorAll(".cal-week")].flatMap((week, number) => {
            const days = [...week.querySelectorAll(".cal-day")].map((day) => day.getBoundingClientRect());

            return [...week.querySelectorAll(".cal-bars > li")]
                .filter((item) => item.offsetParent)
                .map((item) => {
                    const box = item.firstElementChild.getBoundingClientRect();
                    const middle = (day) => (day.left + day.right) / 2;

                    return {
                        week: number, top: box.top, bottom: box.bottom, left: box.left, right: box.right,
                        inside: box.bottom <= days[0].bottom && box.top >= days[0].top + 30,
                        days: days.flatMap((day, index) =>
                            box.left < middle(day) && box.right > middle(day) ? [index + 1] : []),
                        said: [...item.classList],
                    };
                });
        })"""
    )


def test_every_bar_covers_its_days_and_none_covers_another(visitor):
    page = visitor()
    found = boxes(page)

    assert len(found) >= 6

    for box in found:
        first = next(int(name[5:]) for name in box["said"] if name.startswith("cal-c"))
        count = next(int(name[5:]) for name in box["said"] if name.startswith("cal-s"))

        assert box["days"] == list(range(first, first + count))
        assert box["inside"]

    for index, one in enumerate(found):
        for other in found[index + 1 :]:
            apart = (
                one["bottom"] <= other["top"]
                or other["bottom"] <= one["top"]
                or one["right"] <= other["left"]
                or other["right"] <= one["left"]
            )
            assert apart, (one, other)


def test_what_does_not_fit_is_counted_and_seen_in_the_week(visitor):
    page = visitor()

    # Seis tareas y tres filas a la vista: la última es para la cuenta.
    assert bars(page, "Cambiar el equipo").count() == 2

    page.get_by_role("link", name="+3 más el 11: ver la semana").click()
    page.wait_for_url("**/calendar?vista=semana&fecha=2026-11-11")

    assert bars(page, "Cambiar el equipo").count() == 5
    expect(bars(page, "Cambiar el equipo 1")).to_contain_text("Mudanza de la oficina")


def test_the_pieces_of_a_task_light_up_together(visitor):
    page = visitor()

    assert bars(page, "Migrar los datos").count() == 4

    bars(page, "Migrar los datos").nth(1).hover()
    expect(page.locator(".cal-bar.is-pointed")).to_have_count(4)

    page.locator("h1").hover()
    expect(page.locator(".cal-bar.is-pointed")).to_have_count(0)


def test_the_layers_apply_on_their_own_and_are_remembered(app, busy, live_server, visitor):
    page = visitor()
    page.evaluate("window.__same = true")

    # Dos seguidas se guardan juntas.
    page.get_by_label("Solo las mías").check()
    page.get_by_label("Mudanza de la oficina").uncheck()
    expect(bars(page, "Migrar los datos")).to_have_count(0)
    expect(page.get_by_label("Solo las mías")).to_be_checked()
    assert page.evaluate("window.__same") is True
    assert live_server.paths.count("/calendar/layers") == 1

    page.reload()
    expect(page.get_by_label("Mudanza de la oficina")).not_to_be_checked()
    page.get_by_label("Mudanza de la oficina").check()
    expect(bars(page, "Migrar los datos")).to_have_count(4)


def test_a_box_changed_while_saving_is_not_lost(visitor):
    page = visitor()
    page.route("**/calendar/layers", lambda route: (page.wait_for_timeout(500), route.continue_()))

    page.get_by_label("Solo las mías").check()
    expect(page.locator("[data-cal-layers][data-submitting]")).to_have_count(1)
    page.get_by_label("Mudanza de la oficina").uncheck()

    expect(bars(page, "Migrar los datos")).to_have_count(0)
    expect(page.get_by_label("Solo las mías")).to_be_checked()
    expect(page.get_by_label("Mudanza de la oficina")).not_to_be_checked()


def test_a_task_is_changed_from_the_panel_without_leaving(visitor):
    page = visitor()
    page.evaluate("window.__same = true")
    bars(page, "Cambiar el equipo 1").click()

    panel = page.locator(".task-panel")
    expect(panel).to_be_visible()
    expect(bars(page, "Cambiar el equipo 1")).to_have_class(re.compile("is-open"))

    panel.locator('a[href*="/fields/dates"]').click()
    dialog = page.locator("dialog[open]")
    dialog.locator('[name="fecha_fin"]').fill("2026-11-13")
    dialog.get_by_role("button", name="Guardar").click()

    expect(page.locator("dialog[open]")).to_have_count(0)
    expect(page.locator(".cal-s4", has_text="Cambiar el equipo 1")).to_have_count(1)
    expect(panel).to_be_visible()
    assert page.evaluate("window.__same") is True


@pytest.mark.parametrize("path", [MONTH, "/calendar?vista=semana&fecha=2026-11-11", "/calendar"])
def test_it_passes_the_checks(visitor, path):
    page = visitor(path)
    # Cada casilla, junto a su nombre y bajo la anterior.
    boxes_at = [box.bounding_box() for box in page.locator(".cal-layers .form-check-input").all()]
    assert len({round(box["x"]) for box in boxes_at}) == 1

    assert inspect(page) == {}
    assert horizontal_overflow(page) == []


def test_on_a_phone_each_week_is_a_list(visitor):
    page = visitor(width=390, height=800)

    assert inspect(page) == {}
    expect(page.locator(".cal-day").first).to_be_hidden()
    expect(page.get_by_role("heading", name="9 al 15 de noviembre")).to_be_visible()
    # Aquí caben todas, una bajo otra, con sus fechas.
    assert bars(page, "Cambiar el equipo").count() == 5
    expect(bars(page, "Cambiar el equipo 5")).to_contain_text("10-11-2026 a 12-11-2026")

    # Todas a la vez: una por una, el desplazamiento de la página las cambia de lugar.
    found = bars(page).evaluate_all(
        """all => all.map((bar) => {
            const { top, bottom, width } = bar.getBoundingClientRect();
            return { top, bottom, width };
        })"""
    )
    assert all(box["width"] > 300 for box in found)
    assert all(one["bottom"] <= other["top"] for one, other in pairwise(found))


def test_without_javascript_the_layers_have_their_button(app, busy, live_server, browser):
    context = browser.new_context(base_url=live_server.url, java_script_enabled=False)
    page = context.new_page()
    test_browser.enter(page, "marcela.rojas")
    page.goto(MONTH)
    page.get_by_label("Mudanza de la oficina").uncheck()
    page.get_by_role("button", name="Aplicar").click()

    expect(page.get_by_label("Mudanza de la oficina")).not_to_be_checked()
    assert bars(page, "Migrar los datos").count() == 0
    assert page.url.endswith(MONTH)
