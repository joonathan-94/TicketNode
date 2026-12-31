"""Los reportes y el dashboard, con tickets, activos y proyectos, en un navegador de verdad: que
se lean en los dos temas, quepan en un celular y sus gráficos se recorran con el teclado."""

import pytest

from src.ticketnode.seeds import seed_demo_assets, seed_demo_projects
from src.ticketnode.sla import periods as sla_periods
from tests import test_browser
from tests.demo_data import DEMO_PASSWORD, NOW
from tests.test_browser import (
    expect,
    horizontal_overflow,
    inspect,
    open_page,
    sign_in,
    visit,
)

browser = test_browser.browser
live_server = test_browser.live_server

PAGES = ("/dashboard", "/reports?periodo=90", "/reports/assets?periodo=365", "/reports/projects?periodo=90")


@pytest.fixture()
def full(app, seeded, remember, monkeypatch):
    def load():
        seed_demo_assets(NOW)
        seed_demo_projects(NOW)

    with app.app_context():
        remember("demo_reports", load)
    monkeypatch.setattr(sla_periods, "current_time", lambda: NOW)


@pytest.fixture()
def boss(full, live_server, browser):
    page, problems = open_page(browser, live_server)
    sign_in(page, "marcela.rojas", DEMO_PASSWORD)
    page.problems = problems

    return page


@pytest.mark.parametrize("path", PAGES)
def test_the_full_screens_are_accessible_and_fit(boss, path):
    response, violations = visit(boss, path)

    assert response.status == 200 and violations == []
    assert inspect(boss) == {}
    assert horizontal_overflow(boss) == []
    assert boss.problems.errors == []


def test_a_chart_is_read_with_the_keyboard(boss):
    visit(boss, "/reports?periodo=90")
    plot = boss.locator(".sprint-chart__plot").first
    plot.focus()
    boss.keyboard.press("End")
    tip = boss.locator(".sprint-chart__tip").first

    expect(tip).to_be_visible()
    expect(tip).to_contain_text("Creados")
    expect(tip).to_contain_text("Resueltos")
    last = tip.inner_text()
    boss.keyboard.press("ArrowLeft")
    assert tip.inner_text() != last


def test_on_paper_only_the_report_remains(boss):
    visit(boss, "/reports?periodo=90")
    boss.emulate_media(media="print")

    for hidden in (".app-sidebar", ".app-topbar", ".page-tabs", ".report-filters", ".report-table"):
        expect(boss.locator(hidden).first).to_be_hidden()

    expect(boss.locator(".kpi-card").first).to_be_visible()
    expect(boss.locator(".sprint-chart__plot").first).to_be_visible()
