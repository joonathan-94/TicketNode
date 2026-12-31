"""El panel de los proyectos y el informe para imprimir (docs/06, RN-237 y RN-238). De dónde sale la
salud está en `test_project_health.py`."""

import re
from datetime import datetime, timedelta

import pytest

from src.ticketnode.extensions import db
from src.ticketnode.formatting import local_day
from src.ticketnode.models import ProjectHistory, Proyecto, User
from src.ticketnode.projects.overview import OVERVIEW_VIEWS, load_overview
from src.ticketnode.projects.service import ACTIONS, change_state, set_archived
from src.ticketnode.projects.status_updates import publish_status
from src.ticketnode.security import can_view_project
from src.ticketnode.sla.periods import current_time
from src.ticketnode.tasks.service import block_task
from tests import group_helpers, project_helpers
from tests.project_helpers import new_project, team_project, who
from tests.task_helpers import (
    load_project,
    milestone_type,
    move,
    new_field,
    new_task,
)
from tests.test_pages_smoke import QueryCounter
from tests.ticket_helpers import login, plain_text, text

people = group_helpers.people
team = project_helpers.team


@pytest.fixture()
def ctx(app, team):
    with app.app_context():
        yield team


def day(offset: int) -> str:
    return (local_day(current_time()) + timedelta(days=offset)).isoformat()


def running(team, name, by="sup", *, private=False, **changes) -> Proyecto:
    build = new_project if private else team_project
    project = build(team, by, nombre=name, **changes)
    change_state(project, ACTIONS["start"], actor=who(team, by), reason=None)
    db.session.commit()

    return project


def overview(team, key="sup", **options):
    return load_overview(who(team, key), current_time(), **options)


def names(rows) -> list[str]:
    return [row.project.nombre for row in rows]


def age(project, days: int) -> None:
    """Como si nada hubiera cambiado en el proyecto desde hace `days` días."""
    moment = current_time() - timedelta(days=days)
    db.session.execute(
        db.update(Proyecto)
        .where(Proyecto.id == project.id)
        .values(
            fecha_creacion=moment, fecha_modificacion=moment, fecha_inicio_real=local_day(moment)
        )
    )
    db.session.execute(
        db.update(ProjectHistory)
        .where(ProjectHistory.proyecto_id == project.id)
        .values(fecha_hora=moment)
    )
    db.session.commit()


@pytest.fixture()
def panel(ctx):
    """Uno en cada situación."""
    late = running(ctx, "Tarde")
    new_task(ctx, late, "Medir", by="sup", to=("sup",), fecha_fin=day(-1))
    risk = running(ctx, "Justo")

    for i in range(9):
        new_task(ctx, risk, f"Tarea {i}", by="sup", to=("sup",), fecha_fin=day(5))

    new_task(ctx, risk, "Vencida", by="sup", fecha_fin=day(-1))
    fine = running(ctx, "Bien")
    new_task(ctx, fine, "Entrega", by="sup", to=("sup",), tipo_id=milestone_type(), fecha_fin=day(9))
    running(ctx, "Sin fechas")
    team_project(ctx, nombre="Por empezar")
    paused = running(ctx, "Pausado")
    change_state(paused, ACTIONS["pause"], actor=who(ctx, "sup"), reason=None)
    running(ctx, "Personal", private=True, metodologia="PERSONAL")
    done = running(ctx, "Hecho")
    change_state(done, ACTIONS["complete"], actor=who(ctx, "sup"), reason=None)
    kept = running(ctx, "Archivado")
    set_archived(kept, True, actor=who(ctx, "sup"))
    db.session.commit()

    return ctx


# --- Qué trae ---------------------------------------------------------------------------------


def test_what_needs_attention_comes_first(panel):
    found = overview(panel)

    assert names(found.rows) == [
        "Tarde", "Justo", "Bien", "Sin fechas", "Por empezar", "Pausado"
    ]
    assert {key: names(found.of(key)) for key in OVERVIEW_VIEWS} == {
        "todos": names(found.rows),
        "atrasados": ["Tarde"],
        "en-riesgo": ["Justo"],
        "en-plazo": ["Bien"],
        "sin-fechas": ["Sin fechas"],
        "por-empezar": ["Por empezar"],
        "en-pausa": ["Pausado"],
        "vencidas": ["Tarde", "Justo"],
        "sin-responsable": ["Justo"],
        "sin-actividad": [],
        "sin-contar": [],
    }
    assert found.counts == {key: len(found.of(key)) for key in OVERVIEW_VIEWS}
    assert (found.overdue, found.unassigned) == (2, 1)
    assert found.rows[2].milestone.titulo == "Entrega"


@pytest.mark.parametrize("key", ["sup", "sup2", "admin"])
def test_it_shows_only_what_each_person_already_sees(ctx, key):
    running(ctx, "Del grupo")
    running(ctx, "Privado de Diego", "tec", private=True)
    running(ctx, "Privado de otra Supervisora", "sup2", private=True)
    user = who(ctx, key)
    projects = db.session.scalars(db.select(Proyecto))

    assert set(names(overview(ctx, key).rows)) == {
        project.nombre for project in projects if can_view_project(user, project)
    }


def test_filtering_by_group(ctx):
    running(ctx, "Del grupo")
    running(ctx, "Privado", private=True)

    assert names(overview(ctx, group_id=ctx["group_id"]).rows) == ["Del grupo"]


def test_a_parent_task_is_not_missing_a_person(ctx):
    project = running(ctx, "Fases")
    phase = new_task(ctx, project, "Fase", by="sup")
    new_task(ctx, project, "Con persona", by="sup", parent=phase, to=("sup",))
    assert overview(ctx).unassigned == 0

    move(ctx, new_task(ctx, project, "Ya hecha", by="sup"), by="sup")
    assert overview(ctx).unassigned == 0

    new_task(ctx, project, "De nadie", by="sup", parent=phase)
    assert overview(ctx).unassigned == 1


def test_a_quiet_project_is_marked(app, ctx):
    project = running(ctx, "Quieto")
    age(project, 13)
    assert names(overview(ctx).of("sin-actividad")) == []

    age(project, 15)
    assert names(overview(ctx).of("sin-actividad")) == ["Quieto"]

    # 0 no marca ninguno.
    app.config["INACTIVE_PROJECT_DAYS"] = 0
    assert names(overview(ctx).of("sin-actividad")) == []
    app.config["INACTIVE_PROJECT_DAYS"] = 14

    # Cualquier cosa que pase dentro de él cuenta.
    new_task(ctx, project, by="sup")
    assert names(overview(ctx).of("sin-actividad")) == []


def test_a_week_without_telling_how_it_goes(ctx):
    project, private = running(ctx, "De equipo"), running(ctx, "Privado", private=True)
    age(project, 6)
    age(private, 30)
    assert names(overview(ctx).of("sin-contar")) == []

    age(project, 7)
    assert names(overview(ctx).of("sin-contar")) == ["De equipo"]

    publish_status(project, "EN_PLAZO", "Bien.", actor=who(ctx, "sup"))
    db.session.commit()
    assert names(overview(ctx).of("sin-contar")) == []


def test_many_projects_cost_the_same_as_one(ctx):
    counts = []

    # La primera lee además la configuración.
    for amount in (1, 1, 4):
        for i in range(amount):
            project = running(ctx, f"Proyecto {len(counts)}-{i}")
            new_task(ctx, project, by="sup", tipo_id=milestone_type(), fecha_fin=day(3))
            publish_status(project, "EN_PLAZO", "Bien.", actor=who(ctx, "sup"))

        db.session.commit()
        db.session.expire_all()
        user = db.session.get(User, ctx["sup"]["id"])
        _ = user.rol.codigo

        with QueryCounter() as counter:
            load_overview(user, current_time())

        counts.append(counter.count)

    assert counts[1] == counts[2]


# --- La pantalla ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("key", "status"), [("sup", 200), ("admin", 200), ("tec", 403), ("req", 403)]
)
def test_who_opens_the_panel(client, team, key, status):
    login(client, team[key])
    assert client.get("/projects/overview").status_code == status

    if status == 200:
        assert "No hay proyectos abiertos que puedas ver" in text(client.get("/projects/overview"))

    if key != "req":
        assert ('href="/projects/overview"' in text(client.get("/projects"))) == (status == 200)


def shown(response) -> list[str]:
    return re.findall(r'<th scope="row"> <a [^>]*>([^<]+)<', text(response))


def test_the_panel_on_the_screen(client, panel):
    login(client, panel["sup"])
    page = client.get("/projects/overview")

    assert shown(page) == ["Tarde", "Justo", "Bien", "Sin fechas", "Por empezar", "Pausado"]
    assert "Atrasados (1)" in plain_text(page) and "Sin actividad (0)" not in plain_text(page)
    assert "desde el 10 % de las tareas sin terminar vencidas" in plain_text(page)
    assert shown(client.get("/projects/overview?vista=atrasados")) == ["Tarde"]
    assert shown(client.get("/projects/overview?vista=inventada&grupo=abc")) == shown(page)
    assert "Ningún proyecto está así." in text(client.get("/projects/overview?vista=sin-contar"))

    group = panel["group_id"]
    filtered = text(client.get(f"/projects/overview?vista=atrasados&grupo={group}"))
    # Cambiar de vista conserva el grupo, y al revés.
    assert f"/projects/overview?vista=en-riesgo&amp;grupo={group}" in filtered
    assert '<input type="hidden" name="vista" value="atrasados">' in filtered


def test_the_numbers_lead_to_those_tasks(client, panel):
    login(client, panel["sup"])
    links = re.findall(
        r'href="(/projects/\d+/list\?[^"]+)" aria-label="(\d+) (vencidas?|sin responsable) en', text(client.get("/projects/overview"))
    )
    assert len(links) == 3

    for url, count, _what in links:
        page = text(client.get(url.replace("&amp;", "&")))
        assert len(re.findall(r"<tr\b[^>]*data-task=", page)) == int(count), url


# --- La salud en las demás pantallas ----------------------------------------------------------


def test_the_front_page_and_the_summary_tell_the_same(client, app, panel):
    login(client, panel["sup"])
    cards = {
        re.search(r'project-card__name">([^<]+)<', card).group(1): card
        for card in text(client.get("/projects")).split('<a class="project-card"')[1:]
    }
    levels = {"Tarde": "Atrasado", "Justo": "En riesgo", "Bien": "En plazo"}

    for name, level in levels.items():
        number = db.session.scalar(db.select(Proyecto.public_id).where(Proyecto.nombre == name))
        assert level in cards[name], name
        assert f"Según sus fechas {level}" in plain_text(client.get(f"/projects/{number}"))

    assert not any(level in cards["Pausado"] for level in levels.values())


# --- El informe -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("key", "status"),
    [("tec", 200), ("tec2", 200), ("admin", 200), ("sup", 404), ("req", 403)],
)
def test_who_opens_the_report(client, app, team, key, status):
    with app.app_context():
        number = new_project(team, "tec", members=("tec2",)).public_id

    login(client, team[key])
    assert client.get(f"/projects/{number}/report").status_code == status


def test_the_report_brings_it_together(client, app, team):
    with app.app_context():
        project = running(team, "Red nueva", "tec", private=True, objetivo="Que <no> se caiga.")
        number = project.public_id
        phase = new_task(team, project, "Fase")
        stuck = new_task(team, project, "Medir", parent=phase, to=("tec",), fecha_fin=day(-1))
        block_task(stuck, "Falta el permiso", actor=who(team, "tec"))
        new_task(team, project, "Entrega", tipo_id=milestone_type(), fecha_fin=day(4))
        new_field(team, project, "Sala")
        db.session.commit()

    login(client, team["tec"])
    page = client.get(f"/projects/{number}/report")
    found = plain_text(page)

    assert "Que &lt;no&gt; se caiga." in text(page)
    assert "Según sus fechas: Atrasado 1 de 2 tareas sin terminar está vencida." in found
    attention = found.split("Necesitan atención")[1].split("Avance por tarea principal")[0]
    # Vencida y bloqueada, una sola vez.
    assert attention.count("Medir") == 1 and "Bloqueada: Falta el permiso" in attention
    tasks = found.split("Avance por tarea principal")[-1]
    # La fase no «carece» de responsable: los tienen sus subtareas.
    assert "Fase" in tasks and "—" in tasks and "Medir" not in tasks and "Hito" in tasks
    assert "data-print" in text(page)


def test_the_report_of_a_finished_project_asks_for_nothing(client, app, team):
    with app.app_context():
        project = running(team, "Red nueva", "tec", private=True)
        number = project.public_id
        new_task(team, project, "Olvidada", fecha_fin=day(-1))
        change_state(project, ACTIONS["complete"], actor=who(team, "tec"), reason=None)
        db.session.commit()
        end = load_project(number).fecha_fin_real

    login(client, team["tec"])
    found = plain_text(client.get(f"/projects/{number}/report"))
    assert "Necesitan atención" not in found and "Vencidas" not in found
    assert f"Completado {datetime.strftime(end, '%d-%m-%Y')}" in found
