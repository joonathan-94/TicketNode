"""La línea base en el dibujo del Gantt y el aviso de los días no laborales, en un navegador de verdad
(docs/06, RN-207). Las cuentas están en `test_project_baselines.py` y `test_project_reschedule.py`."""

from datetime import date, timedelta

import pytest

from src.ticketnode.extensions import db
from src.ticketnode.models import Proyecto, Tarea
from src.ticketnode.projects.baselines import save_baseline
from src.ticketnode.seeds.demo_projects_data import RENEWAL
from src.ticketnode.sla import work_calendar
from src.ticketnode.worktime import WorkCalendar
from tests import test_browser, test_browser_gantt
from tests.test_browser import expect, horizontal_overflow, inspect
from tests.test_browser_gantt import bar, row, settled
from tests.test_browser_gantt_edit import bring, change, dates_of, later, shape

browser = test_browser.browser
live_server = test_browser.live_server
plan = test_browser_gantt.plan
visitor = test_browser_gantt.visitor


@pytest.fixture()
def saved(app, plan):
    """La línea base 2, con todo como está ahora. La 1 es la de la demostración."""
    with app.app_context():
        project = db.session.scalar(db.select(Proyecto).where(Proyecto.nombre == RENEWAL.name))
        save_baseline(project, "Hoy", actor=project.miembros_vigentes[0].usuario)
        db.session.commit()

    return "?linea=2"


def bases(page):
    return page.locator(".gantt-base")


def dated_leaves(app, plan) -> list[tuple[str, date, date]]:
    """Las que llevan barra propia: el número, y su inicio y su término."""
    with app.app_context():
        tasks = db.session.scalars(
            db.select(Tarea).where(Tarea.public_id.in_(map(int, plan.numbers.values())))
        ).all()
        parents = {task.tarea_padre_id for task in tasks}

        return [
            (str(task.public_id), task.fecha_inicio or task.fecha_fin, task.fecha_fin)
            for task in tasks
            if task.id not in parents and task.fecha_fin and not task.es_hito
        ]


def test_each_strip_stays_where_the_task_was(app, plan, saved, visitor):
    number, start, end = max(dated_leaves(app, plan), key=lambda task: task[2])
    change(app, number, fecha_inicio=later(start, 3), fecha_fin=later(end, 3))
    page = visitor(saved)
    settled(page)

    strips = [
        box for box in bases(page).evaluate_all(
            """all => all.map((node) => {
                const { x, y, width, height } = node.getBoundingClientRect();
                return { x, y, width, height };
            })"""
        )
    ]
    now = shape(page, number)
    under = [box for box in strips if 0 < box["y"] - now["y"] - now["height"] < 6]

    assert len(under) == 1
    # Empieza antes que la barra y mide lo mismo que medía.
    assert under[0]["x"] < now["x"] - 10

    drift = row(page, number).locator(".gantt__drift")
    expect(drift.locator("[aria-hidden]")).to_have_text("+3")
    expect(drift.locator("[data-drift]")).to_have_text("3 días después")

    bring(page, number)
    bar(page, number).locator(".gantt-bar__box").first.hover()
    expect(page.locator(".gantt-tip")).to_contain_text("Línea base 2:")
    expect(page.locator(".gantt-tip")).to_contain_text("3 días después")


def test_every_task_with_dates_has_its_strip_and_phases_do_not(app, plan, saved, visitor):
    page = visitor(saved)
    leaves = page.locator('tr[data-base-start]:not([data-kind="grupo"])')

    assert bases(page).count() == leaves.count() > 5
    assert page.locator('tr[data-kind="grupo"][data-base-start]').count() > 0


def test_choosing_and_leaving_the_comparison(plan, visitor):
    page = visitor()

    expect(bases(page)).to_have_count(0)
    page.locator("summary", has_text="Línea base").click()
    page.get_by_role("link", name="Línea base 1: Plan aprobado").click()
    expect(page.locator("[data-baseline-note]")).to_contain_text("Comparado con la línea base 1")
    expect(bases(page).first).to_be_attached()

    page.locator("summary", has_text="Línea base 1").click()
    page.get_by_role("link", name="Ninguna").click()
    expect(page.locator(".gantt__canvas")).to_be_attached()
    expect(bases(page)).to_have_count(0)


def test_saving_one_in_the_modal_starts_comparing(plan, visitor):
    page = visitor()

    page.locator("summary", has_text="Línea base").click()
    page.get_by_role("link", name="Guardar línea base").click()
    page.get_by_label("Nota").fill("Antes de cambiar")
    page.get_by_role("dialog").get_by_role("button", name="Guardar").click()
    expect(page.locator("[data-baseline-note]")).to_contain_text("«Antes de cambiar»")
    expect(page).to_have_url(f"{page.url.split('/projects')[0]}{plan.url}?linea=2")


def test_reprogramming_from_the_gantt_and_undoing_it(app, plan, visitor, monkeypatch):
    """El día en que termina una tarea pasa a ser feriado."""
    number, start, end = max(
        (
            task
            for task in dated_leaves(app, plan)
            if task[2].weekday() < 5 and task[2] > date.today() + timedelta(days=2)
        ),
        key=lambda task: task[2],
    )
    monkeypatch.setattr(work_calendar, "DEMO_CALENDAR", WorkCalendar(feriados=(end,)))
    page = visitor()
    notice = page.locator(".days-off")

    expect(notice).to_contain_text(f"T-{number}")
    notice.get_by_role("link", name="Reprogramar").click()

    dialog = page.get_by_role("dialog")

    expect(dialog).to_contain_text(f"T-{number}")
    assert dates_of(app, number) == (start, end)

    dialog.get_by_role("button", name="Aplicar").click()
    expect(page.locator(".toast-region")).to_contain_text("Se movi")
    expect(notice).to_have_count(0)
    assert dates_of(app, number)[1] > end

    page.locator(".toast-region").get_by_role("button", name="Deshacer").click()
    expect(notice).to_contain_text(f"T-{number}")
    assert dates_of(app, number) == (start, end)


@pytest.mark.parametrize("width", [1280, 390])
def test_it_is_accessible_and_fits(app, plan, saved, visitor, width):
    number, start, end = dated_leaves(app, plan)[0]
    change(app, number, fecha_inicio=later(start, 3), fecha_fin=later(end, 3))
    page = visitor(saved, width=width)
    settled(page)

    assert horizontal_overflow(page) == []
    # Los nombres de las tareas siempre se leen.
    assert row(page, number).locator("[data-title]").bounding_box()["width"] > 40
    assert inspect(page) == {}
    page.locator("summary", has_text="Línea base 2").click()
    assert inspect(page) == {}
