"""Descargar los proyectos y sus tareas (docs/06, RN-238). Cómo se escribe el archivo y por qué nada se
ejecuta al abrirlo está en `test_exports.py`."""

import io
from datetime import datetime

import pytest
from openpyxl import load_workbook

from src.ticketnode import exports
from src.ticketnode.extensions import db
from src.ticketnode.models import AdminAuditLog, FieldType
from src.ticketnode.projects.service import ACTIONS, change_state
from src.ticketnode.projects.status_updates import publish_status
from tests import group_helpers, project_helpers
from tests.project_helpers import new_project, team_project, who
from tests.task_helpers import (
    load_project,
    milestone_type,
    move,
    new_field,
    new_label,
    new_task,
)
from tests.test_exports import read_csv
from tests.test_pages_smoke import QueryCounter
from tests.ticket_helpers import login, text

people = group_helpers.people
team = project_helpers.team


@pytest.fixture()
def project(app, team):
    """El proyecto Scrum de Diego, con una fase, dos tareas y un hito."""
    with app.app_context():
        found = new_project(
            team, "tec", members=("tec2",), metodologia="SCRUM", fecha_fin="2026-11-30"
        )
        change_state(found, ACTIONS["start"], actor=who(team, "tec"), reason=None)
        label = new_label(team, found, "Urgente")
        hours = new_field(team, found, "Metros", FieldType.NUMERO)
        phase = new_task(team, found, "Fase")
        new_task(
            team, found, "Medir", parent=phase, to=("tec", "tec2"), label_ids=[label.id],
            custom={hours.clave: "12,5"}, fecha_inicio="2026-11-02", fecha_fin="2026-11-04",
            estimacion="3",
        )
        move(team, new_task(team, found, "Cablear"))
        new_task(team, found, "Entrega", tipo_id=milestone_type(), fecha_fin="2026-11-20")

        return found.public_id


def as_dicts(response) -> list[dict]:
    headers, *rows = read_csv(response)

    return [dict(zip(headers, row, strict=True)) for row in rows]


def as_sheet(response) -> list[dict]:
    headers, *rows = load_workbook(io.BytesIO(response.data)).active.iter_rows(values_only=True)

    return [dict(zip(headers, row, strict=True)) for row in rows]


def exported(app) -> list[AdminAuditLog]:
    with app.app_context():
        return [
            entry
            for entry in db.session.scalars(db.select(AdminAuditLog).order_by(AdminAuditLog.id))
            if entry.accion == "DATOS_EXPORTADOS"
        ]


@pytest.mark.parametrize(
    ("key", "status"),
    [("tec", 200), ("tec2", 200), ("admin", 200), ("sup", 404), ("req", 403)],
)
def test_who_downloads_the_tasks(client, app, team, project, key, status):
    login(client, team[key])
    response = client.get(f"/projects/{project}/export?formato=csv")

    assert response.status_code == status
    # Solo queda anotado lo que de verdad salió.
    assert len(exported(app)) == (status == 200)


def test_the_tasks_of_a_project(client, app, team, project):
    login(client, team["tec"])
    response = client.get(f"/projects/{project}/export?formato=xlsx")
    rows = as_sheet(response)

    assert f"ticketnode-P-{project}-tareas-" in response.headers["Content-Disposition"]
    # En el orden de la Lista, con los números y las fechas como tales.
    assert [row["Título"] for row in rows] == ["Fase", "Medir", "Cablear", "Entrega"]
    measured = rows[1]
    assert measured["Dentro de"].endswith("Fase") and measured["Nivel"] == 2
    assert measured["Inicio previsto"] == datetime(2026, 11, 2)
    assert (measured["Metros"], measured["Estimación (puntos)"]) == (12.5, 3)
    assert (measured["Etiquetas"], measured["Responsables"]) == (
        "Urgente", "Diego Soto, Valentina Pizarro"
    )
    assert (rows[2]["Avance (%)"], rows[3]["Avance (%)"]) == (100, None)
    assert "Sprint" in rows[0] and "Versión" in rows[0]


def test_only_what_the_project_uses_has_a_column(client, app, team):
    with app.app_context():
        number = new_project(team, "tec").public_id
        new_task(team, load_project(number))

    login(client, team["tec"])
    row = as_dicts(client.get(f"/projects/{number}/export?formato=csv"))[0]
    assert "Sprint" not in row and "Versión" not in row and "Metros" not in row


def test_the_filters_of_the_view_apply(client, app, team, project):
    login(client, team["tec"])
    url = f"/projects/{project}/export?formato=csv&estado=sin-terminar&q=medir"
    assert [row["Título"] for row in as_dicts(client.get(url))] == ["Medir"]

    entry = exported(app)[-1]
    assert "q" in str(entry.valor_nuevo) and "medir" in str(entry.valor_nuevo)
    # Los botones de cada vista llevan los suyos.
    for view in ("list", "table"):
        page = text(client.get(f"/projects/{project}/{view}?q=medir"))
        assert f"/projects/{project}/export?formato=csv&amp;" in page and "q=medir" in page


def test_the_projects_of_the_front_page(client, app, team, project):
    with app.app_context():
        found = load_project(project)
        publish_status(found, "EN_RIESGO", "Falta un permiso.", actor=who(team, "tec"))
        db.session.commit()
        new_project(team, "tec", nombre="=1+1")
        team_project(team, "sup", nombre="De otro equipo")

    login(client, team["tec"])
    rows = {row["Nombre"]: row for row in as_sheet(client.get("/projects/export?formato=xlsx"))}

    assert set(rows) == {"Renovación de equipos", "=1+1"}
    row = rows["Renovación de equipos"]
    assert (row["Estado"], row["Salud publicada"], row["Tareas"]) == ("En curso", "En riesgo", 3)
    assert row["Término previsto"] == datetime(2026, 11, 30)
    assert rows["=1+1"]["Salud calculada"] is None

    filtered = as_dicts(client.get("/projects/export?formato=csv&estado=PLANIFICADO"))
    assert [row["Nombre"] for row in filtered] == ["'=1+1"]


def test_an_unknown_format_or_too_many_rows(client, app, team, project, monkeypatch):
    login(client, team["tec"])

    for url in ("/projects/export", f"/projects/{project}/export"):
        assert client.get(url).status_code == 404
        assert client.get(f"{url}?formato=pdf").status_code == 404

    monkeypatch.setattr("src.ticketnode.projects.export_routes.MAX_EXPORT_ROWS", 0)
    back = client.get(f"/projects/{project}/export?formato=csv&q=medir")
    assert back.status_code == 302
    # Vuelve a la vista con los filtros puestos, para acotarlos.
    assert back.location == f"/projects/{project}/list?q=medir"
    assert client.get("/projects/export?formato=csv").location == "/projects"
    assert exported(app) == []


def test_it_waits_its_turn(client, team, project, monkeypatch):
    login(client, team["tec"])
    taken = 0

    while exports._EXPORT_SLOTS.acquire(blocking=False):
        taken += 1

    try:
        response = client.get("/projects/export?formato=csv", follow_redirects=True)
        assert exports.EXPORTS_BUSY_MESSAGE in text(response)
    finally:
        for _ in range(taken):
            exports._EXPORT_SLOTS.release()


def test_more_rows_do_not_mean_more_queries(client, app, team, project):
    login(client, team["tec"])
    client.get(f"/projects/{project}/export?formato=csv")
    counts = []

    for extra in (0, 6):
        with app.app_context():
            for i in range(extra):
                new_task(team, load_project(project), f"Otra {i}", to=("tec",))

            with QueryCounter() as counter:
                client.get(f"/projects/{project}/export?formato=csv")

            counts.append(counter.count)

    assert counts[0] == counts[1]
