"""Los reportes de activos y de proyectos, y sus archivos (docs/06, RN-180, RN-262 y RN-263).

Lo importante, igual que en el de tickets: cada cifra que enlaza con un listado es su total, cada
persona ve solo lo que ya podía ver y el archivo trae lo mismo que la pantalla.
"""

import html
import io
import re
from datetime import date, timedelta
from itertools import pairwise

import pytest
from openpyxl import load_workbook

from src.ticketnode import settings
from src.ticketnode.assets.queries import AssetFilters, list_assets
from src.ticketnode.configuration import save_setting
from src.ticketnode.exports import About, Graph, Table, to_xlsx
from src.ticketnode.extensions import db
from src.ticketnode.models import Activo, AdminAuditLog, TaskCategory, TicketAsset, User
from src.ticketnode.reports import preset_period
from src.ticketnode.reports.assets import (
    AssetReportFilters,
    _first_of_month_after,
    asset_alerts,
    build_asset_report,
)
from src.ticketnode.reports.projects import ProjectReportFilters, build_project_report
from src.ticketnode.seeds import seed_demo_assets
from src.ticketnode.sla import periods as sla_periods
from tests import group_helpers, project_helpers
from tests.demo_data import DEMO_PASSWORD, NOW, SOLICITANTES
from tests.project_helpers import new_project, team_project, who
from tests.task_helpers import milestone_type, move, new_task
from tests.test_exports import read_csv, read_xlsx
from tests.ticket_helpers import login, person, text

people = group_helpers.people
team = project_helpers.team
TODAY = NOW.date()
BOSS = "marcela.rojas"
ASSET_LINK = re.compile(r'<a\s+href="(/assets\?[^"]+)"\s+aria-label="(\d+) activos: ([^"]+)"')


def sign_in(client, username=BOSS):
    login(client, {"username": username, "password": DEMO_PASSWORD})


def user(username=BOSS):
    return db.session.scalar(db.select(User).where(User.username == username))


@pytest.fixture()
def inventory(app, seeded, remember, monkeypatch):
    """Los tickets y los activos de la demostración, con «hoy» en su fecha."""
    remember("demo_assets_report", lambda: seed_demo_assets(NOW))
    monkeypatch.setattr(sla_periods, "current_time", lambda: NOW)


def asset_report(days=365, **extra):
    return build_asset_report(user(), AssetReportFilters(preset_period(days, TODAY), **extra), NOW)


# --- Activos -----------------------------------------------------------------------------


def test_every_asset_figure_is_the_total_of_its_list(inventory, app):
    with app.app_context():
        place = db.session.scalar(db.select(Activo.ubicacion_id).where(Activo.ubicacion_id.is_not(None)))

        for extra in ({}, {"kind": "PORTATIL"}, {"location_id": place}):
            report = asset_report(**extra)
            counts = [
                report.in_service, report.assigned, report.available, report.in_repair,
                report.review, report.warranty_due,
                *(row.count for rows in (report.by_type, report.by_condition, report.by_location) for row in rows),
            ]

            for count in counts:
                if count.listing is not None:
                    assert list_assets(count.listing, today=TODAY).total == count.value, count

            for rows in (report.by_type, report.by_condition, report.by_location, report.by_age):
                assert sum(row.count.value for row in rows) == report.in_service.value > 0


def test_the_dashboard_counts_the_same_alerts(inventory, app):
    with app.app_context():
        report = asset_report()

        assert asset_alerts(TODAY) == (report.review, report.warranty_due)
        assert report.review.value > 0


def test_the_figures_of_the_page_lead_to_their_lists(inventory, client):
    sign_in(client)
    page = client.get("/reports/assets?periodo=365").get_data(as_text=True)
    links = ASSET_LINK.findall(page)

    assert len(links) > 8

    for href, value, what in links:
        listing = client.get(html.unescape(href)).get_data(as_text=True)
        assert f"{value} activo" in text_of(listing), what


def text_of(page: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", page))


def test_the_failing_assets_count_the_tickets_of_the_period(inventory, app):
    with app.app_context():
        report = asset_report()
        linked = db.session.query(TicketAsset).count()

        assert [row.tickets for row in report.failing] == sorted(
            (row.tickets for row in report.failing), reverse=True
        )
        assert 0 < report.tickets <= linked
        assert all(row.per_unit == row.tickets / row.units for row in report.models)
        assert asset_report(days=7).tickets <= report.tickets


def test_the_quarters_cover_the_next_twelve_months_without_gaps(inventory, app):
    with app.app_context():
        quarters = asset_report().quarters
        ends = list(
            db.session.scalars(
                db.select(Activo.fecha_fin_garantia).where(
                    Activo.activo.is_(True), Activo.estado != "EXTRAVIADO"
                )
            )
        )

    assert quarters[0].first == TODAY
    assert all(
        after.first == before.last + timedelta(days=1)
        for before, after in pairwise(quarters)
    )
    assert sum(quarter.warranties for quarter in quarters) == sum(
        1 for end in ends if end and TODAY <= end <= quarters[-1].last
    )


def test_a_quarter_starts_the_first_day_of_its_month_also_across_years():
    assert _first_of_month_after(date(2026, 11, 30), 3) == date(2027, 2, 1)
    assert _first_of_month_after(date(2026, 1, 15), 12) == date(2027, 1, 1)


def test_an_empty_inventory_says_so(app, client, make_user):
    login(client, make_user("SUPERVISOR", username="jefa"))

    assert "No hay activos en servicio que mostrar" in text(client.get("/reports/assets"))


# --- Proyectos ---------------------------------------------------------------------------


@pytest.fixture()
def work(app, team):
    """Un proyecto de equipo de Supervisión con dos terminadas (una tarde), una pendiente, un hito
    y una fase con una subtarea; y uno personal, que no debe contar."""
    with app.app_context():
        today = sla_periods.current_time().date()
        project = team_project(team, members=("tec",))
        in_time = new_task(team, project, "A tiempo", by="sup", fecha_fin=(today + timedelta(days=5)).isoformat())
        late = new_task(
            team, project, "Tarde", by="sup",
            fecha_inicio=(today - timedelta(days=9)).isoformat(),
            fecha_fin=(today - timedelta(days=5)).isoformat(),
        )
        new_task(team, project, "Pendiente", by="sup")
        new_task(team, project, "Entrega", by="sup", tipo_id=milestone_type(), fecha_fin=today.isoformat())
        phase = new_task(team, project, "Fase", by="sup")
        new_task(team, project, "Medir", by="sup", parent=phase)

        for task in (in_time, late):
            move(team, task, by="sup")

        move(team, new_task(team, project, "Descartada", by="sup"), TaskCategory.CANCELADA, by="sup")
        own = new_project(team, "sup", metodologia="PERSONAL", nombre="Mis cosas")
        move(team, new_task(team, own, "Propia", by="sup"), by="sup")

        return project.id


def project_report(team, key="sup", **extra):
    today = sla_periods.current_time().date()

    return build_project_report(who(team, key), ProjectReportFilters(preset_period(30, today), **extra))


def test_the_project_figures_count_real_work_only(app, team, work):
    with app.app_context():
        report = project_report(team)

        # A tiempo, tarde, pendiente y la subtarea: ni el hito, ni la fase, ni lo cancelado, ni lo personal.
        assert (report.tasks.created, report.tasks.finished) == (4, 2)
        assert (report.tasks.on_time, report.tasks.late, report.tasks.percent) == (1, 1, 50)
        assert report.finished_by_project == {work: 2}
        assert sum(span.created for span in report.spans) == 4
        assert sum(span.finished for span in report.spans) == 2


def test_a_group_leaves_the_others_out(app, team, work):
    with app.app_context():
        assert project_report(team, group_id=999_999).tasks.finished == 0


def test_a_technician_cannot_build_it(app, team, work):
    with app.app_context(), pytest.raises(PermissionError):
        project_report(team, "tec")


def test_the_project_page_shows_each_project(client, team, work):
    login(client, team["sup"])
    page = text(client.get("/reports/projects"))

    assert "Tareas terminadas" in page and "Proyecto por proyecto" in page
    assert "Mis cosas" not in page


# --- Quién entra -------------------------------------------------------------------------


@pytest.mark.parametrize("path", ["/reports/assets", "/reports/projects"])
@pytest.mark.parametrize("suffix", ["", "/export?formato=xlsx", "/export?formato=csv"])
def test_who_gets_in(seeded, client, path, suffix):
    expected = {SOLICITANTES[0]: 403, "diego.soto": 403 if "projects" in path else 200, BOSS: 200}

    for username, status in expected.items():
        sign_in(client, username)
        assert client.get(path + suffix).status_code == status, username
        client.post("/logout")


def test_the_technician_has_no_projects_tab(seeded, client):
    sign_in(client, "diego.soto")
    page = client.get("/reports").get_data(as_text=True)

    assert 'href="/reports/assets' in page and "/reports/projects" not in page


def test_with_projects_off_there_is_no_report_of_them(seeded, app, client, make_user):
    admin = make_user("ADMINISTRADOR", username="admin_tableros")

    with app.app_context():
        save_setting(settings.PROJECTS_ENABLED, False, actor=person(admin["id"]))
        db.session.commit()

    sign_in(client)

    assert client.get("/reports/projects").status_code == 404
    assert "/reports/projects" not in client.get("/reports").get_data(as_text=True)


def test_the_period_is_kept_when_changing_tab(seeded, client):
    sign_in(client)
    page = html.unescape(client.get("/reports?periodo=90").get_data(as_text=True))

    assert "/reports/assets?periodo=90" in page and "/reports/projects?periodo=90" in page


# --- Archivos ----------------------------------------------------------------------------


def test_the_asset_file_has_the_figures_of_the_screen(inventory, app, client):
    sign_in(client)
    workbook = read_xlsx(client.get("/reports/assets/export?formato=xlsx&periodo=365"))
    summary = dict(row[:2] for row in workbook["Resumen"].iter_rows(min_row=2, values_only=True))

    with app.app_context():
        report = asset_report()

    assert workbook.sheetnames[0] == "Portada"
    assert summary["En servicio"] == report.in_service.value
    assert summary["Revisar reemplazo"] == report.review.value
    assert summary["Tickets del período"] == report.tickets


def test_the_inventory_exports_what_the_list_shows(inventory, app, client):
    sign_in(client, "diego.soto")
    rows = read_csv(client.get("/assets/export?formato=csv&tipo=PORTATIL"))

    with app.app_context():
        expected = [item.codigo for item in list_assets(AssetFilters(kind="PORTATIL"), today=TODAY, per_page=100)]
        entry = db.session.scalar(db.select(AdminAuditLog).order_by(AdminAuditLog.id.desc()).limit(1))

        assert entry.accion == "DATOS_EXPORTADOS"

    assert [row[0] for row in rows[1:]] == expected and expected
    assert {row[1] for row in rows[1:]} == {"Notebook"}


def test_a_requester_cannot_export_the_inventory(inventory, client):
    sign_in(client, SOLICITANTES[0])

    assert client.get("/assets/export?formato=csv").status_code == 403


def test_the_project_file_does_not_include_the_personal_ones(client, team, work):
    login(client, team["sup"])
    workbook = read_xlsx(client.get("/reports/projects/export?formato=xlsx"))
    names = [row[1] for row in workbook["Proyectos"].iter_rows(min_row=2, values_only=True)]

    assert names and "Mis cosas" not in names


def book(*tables, about=None):
    return load_workbook(io.BytesIO(to_xlsx(tables, about)))


def test_every_sheet_can_be_filtered_and_keeps_its_headers_in_view():
    sheet = book(Table("Datos", ["Nombre", "Cantidad"], [["a", 1], ["b", 2]]))["Datos"]

    assert sheet.auto_filter.ref == "A1:B3"
    assert sheet.freeze_panes == "A2"
    assert sheet.print_title_rows == "$1:$1"
    assert (sheet["A1"].alignment.horizontal, sheet["B1"].alignment.horizontal) == (None, "right")


def test_a_graph_does_not_cover_itself_and_needs_two_rows():
    graph = Graph("Por mes", ("Entran", "Salen"), "line")
    headers = ["Mes", "Entran", "Salen"]
    sheet = book(Table("Datos", headers, [["ene", 1, 2], ["feb", 3, 4]], graph=graph))["Datos"]
    chart = sheet._charts[0]

    assert chart.title.overlay is False and chart.legend.overlay is False
    assert len(chart.series) == 2
    assert book(Table("Datos", headers, [["ene", 1, 2]], graph=graph))["Datos"]._charts == []


def test_the_cover_goes_first_and_the_notes_of_a_list_last():
    table = Table("Datos", ["Nombre"], [["a"]])
    facts = [("Generado por", "=2+2")]

    assert book(table, about=About("Reporte", facts, cover=True)).sheetnames == ["Portada", "Datos"]
    workbook = book(table, about=About("Listado", facts))
    assert workbook.sheetnames == ["Datos", "Acerca de"]
    # Lo que escribió una persona tampoco se vuelve fórmula aquí.
    cells = [cell for row in workbook["Acerca de"].iter_rows() for cell in row if cell.value == "=2+2"]
    assert [cell.data_type for cell in cells] == ["s"] or cells[0].data_type != "f"
