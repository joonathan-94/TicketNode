"""El calendario de los proyectos (docs/06, RN-208)."""

import re
from datetime import date, timedelta

import pytest

from src.ticketnode.extensions import db
from src.ticketnode.models import TaskCategory, User
from src.ticketnode.projects.service import ACTIONS, change_state, set_archived
from src.ticketnode.sla import work_calendar
from src.ticketnode.tasks import calendar
from src.ticketnode.tasks.calendar import (
    Layers,
    Period,
    Span,
    load_calendar,
    save_layers,
)
from src.ticketnode.worktime import WorkCalendar
from tests import group_helpers, project_helpers
from tests.project_helpers import new_project, team_project, who
from tests.task_helpers import load_project, milestone_type, move, new_task
from tests.test_pages_smoke import QueryCounter
from tests.ticket_helpers import login, plain_text, text

people = group_helpers.people
team = project_helpers.team

# El lunes 9 de noviembre de 2026: ese mes empieza un domingo y termina un lunes.
TODAY = date(2026, 11, 9)
MONTH = Span(Period.MES, TODAY)
WEEK = Span(Period.SEMANA, TODAY)


def on(start: int, end: int | None = None) -> dict:
    return {"fecha_inicio": f"2026-11-{start:02}", "fecha_fin": f"2026-11-{end or start:02}"}


def titles(user, span=MONTH) -> list[str]:
    """Las tareas que se ven, sin repetir las de varias semanas."""
    bars = [bar for week in load_calendar(user, span, TODAY).weeks for bar in week.bars]

    return list(dict.fromkeys(bar.task.titulo for bar in bars))


def shapes(user, title, span=MONTH) -> list[tuple]:
    """Cada trozo de una tarea: la semana, la columna, los días y si viene de antes o sigue."""
    return [
        (number, bar.column, bar.days, bar.before, bar.after)
        for number, week in enumerate(load_calendar(user, span, TODAY).weeks)
        for bar in week.bars
        if bar.task.titulo == title
    ]


# --- Los días --------------------------------------------------------------------------------


def test_a_month_shows_whole_weeks():
    assert MONTH.title == "Noviembre 2026"
    assert (MONTH.first, MONTH.last) == (date(2026, 11, 1), date(2026, 11, 30))
    assert MONTH.mondays == [date(2026, 10, 26) + timedelta(weeks=n) for n in range(6)]
    assert date(2026, 10, 31) not in MONTH
    # Febrero de 2027 ocupa cuatro semanas justas.
    assert len(Span(Period.MES, date(2027, 2, 10)).mondays) == 4


@pytest.mark.parametrize(
    ("day", "title"),
    [
        (date(2026, 11, 11), "9 al 15 de noviembre de 2026"),
        (date(2026, 11, 30), "30 de noviembre al 6 de diciembre de 2026"),
        (date(2027, 1, 1), "28 de diciembre de 2026 al 3 de enero de 2027"),
    ],
)
def test_the_name_of_a_week_only_repeats_what_changes(day, title):
    assert Span(Period.SEMANA, day).title == title


# --- Qué se ve -------------------------------------------------------------------------------


def test_the_tasks_of_every_project_the_person_can_see(app, team):
    with app.app_context():
        mine = new_project(team, "tec", nombre="Mío")
        others = new_project(team, "tec2", nombre="Ajeno")
        shared = team_project(team, members=("tec",), nombre="Del grupo")
        new_task(team, mine, "Mía", **on(10))
        new_task(team, others, "Ajena", by="tec2", **on(10))
        new_task(team, shared, "Del grupo", by="sup", **on(11))
        new_task(team, mine, "Sin fechas")
        new_task(team, mine, "De octubre", fecha_inicio="2026-10-01", fecha_fin="2026-10-02")

        assert titles(who(team, "tec")) == ["Mía", "Del grupo"]
        assert titles(who(team, "tec2")) == ["Ajena"]
        assert titles(who(team, "sup")) == ["Del grupo"]
        assert titles(who(team, "admin")) == ["Mía", "Ajena", "Del grupo"]
        assert titles(who(team, "req")) == []


def test_one_date_is_enough(app, team):
    with app.app_context():
        project = new_project(team, "tec")
        new_task(team, project, "Solo término", fecha_fin="2026-11-12")
        new_task(team, project, "Solo inicio", fecha_inicio="2026-11-13")
        user = who(team, "tec")

        assert shapes(user, "Solo término") == [(2, 4, 1, False, False)]
        assert shapes(user, "Solo inicio") == [(2, 5, 1, False, False)]


def test_what_will_not_be_done_is_left_out(app, team):
    with app.app_context():
        project = new_project(team, "tec")
        move(team, new_task(team, project, "Cancelada", **on(10)), TaskCategory.CANCELADA)
        new_task(team, project, "Sigue", **on(10))

        archived = new_project(team, "tec", nombre="Archivado")
        new_task(team, archived, "Archivada", **on(10))
        set_archived(archived, True, actor=who(team, "tec"))

        cancelled = new_project(team, "tec", nombre="Cancelado")
        new_task(team, cancelled, "De uno cancelado", **on(10))
        change_state(cancelled, ACTIONS["cancel"], actor=who(team, "tec"), reason="No va")
        db.session.commit()

        user = who(team, "tec")
        assert titles(user) == ["Sigue"]
        assert [p.nombre for p in load_calendar(user, MONTH, TODAY).projects] == [
            "Renovación de equipos"
        ]


def test_a_task_split_in_subtasks_is_seen_through_them(app, team):
    with app.app_context():
        project = new_project(team, "tec")
        phase = new_task(team, project, "Fase", **on(9, 20))
        plain = new_task(team, project, "Con subtareas sin fecha", **on(9, 10))
        new_task(team, project, "Parte", parent=phase, **on(11, 12))
        new_task(team, project, "Sin fecha", parent=plain)

        assert titles(who(team, "tec")) == ["Con subtareas sin fecha", "Parte"]


# --- Cómo se dibuja --------------------------------------------------------------------------


def test_a_long_task_goes_on_the_next_week_without_filling_the_weekend(app, team):
    with app.app_context():
        project = new_project(team, "tec")
        new_task(team, project, "Larga", **on(12, 24))
        new_task(team, project, "De sábado", **on(14))
        new_task(team, project, "Hasta el domingo", **on(13, 15))
        user = who(team, "tec")

        assert shapes(user, "Larga") == [
            (2, 4, 2, False, True),
            (3, 1, 5, True, True),
            (4, 1, 2, True, False),
        ]
        # Lo que empieza o termina un día no laboral sí se ve en él.
        assert shapes(user, "De sábado") == [(2, 6, 1, False, False)]
        assert shapes(user, "Hasta el domingo") == [(2, 5, 3, False, False)]


def test_the_holidays_come_from_the_work_calendar(app, team, monkeypatch):
    monkeypatch.setattr(
        work_calendar, "DEMO_CALENDAR", WorkCalendar(feriados=(date(2026, 11, 16),))
    )

    with app.app_context():
        project = new_project(team, "tec")
        new_task(team, project, "Sigue tras el feriado", **on(12, 18))
        new_task(team, project, "En el feriado", **on(16))
        user = who(team, "tec")
        found = load_calendar(user, MONTH, TODAY)
        monday = found.weeks[3].days[0]

        assert (monday.works, monday.holiday) == (False, "Feriado")
        assert [day.works for day in found.weeks[2].days] == [True] * 5 + [False] * 2
        assert shapes(user, "Sigue tras el feriado")[1] == (3, 2, 2, True, False)
        # En su semana van de izquierda a derecha, que es como se acomodan.
        assert [bar.column for bar in found.weeks[3].bars] == [1, 2]


def test_a_full_month_says_how_many_are_left(app, team):
    with app.app_context():
        project = new_project(team, "tec")

        for number in range(4):
            new_task(team, project, f"Tarea {number}", **on(9, 11))

        user = who(team, "tec")
        assert not load_calendar(user, MONTH, TODAY).weeks[2].crowded

        new_task(team, project, "Otra", **on(10, 12))
        # Cabe a la derecha de las demás: no ocupa una fila nueva.
        new_task(team, project, "Al lado", **on(13))
        week = load_calendar(user, MONTH, TODAY).weeks[2]

        assert [day.more for day in week.days] == [1, 2, 2, 1, 0, 0, 0]
        assert [bar.task.titulo for bar in week.bars if bar.extra] == ["Tarea 3", "Otra"]

        # En la semana se ven todas.
        week = load_calendar(user, WEEK, TODAY).weeks[0]
        assert not week.crowded
        assert not any(bar.extra for bar in week.bars)


def test_the_late_ones_are_marked(app, team):
    with app.app_context():
        project = new_project(team, "tec")
        new_task(team, project, "Tarde", **on(3, 6))
        move(team, new_task(team, project, "Hecha", **on(3, 6)))
        new_task(team, project, "Hoy", **on(9))
        bars = [
            bar
            for week in load_calendar(who(team, "tec"), MONTH, TODAY).weeks
            for bar in week.bars
        ]

        assert {bar.task.titulo for bar in bars if bar.late} == {"Tarde"}


# --- Las capas -------------------------------------------------------------------------------


@pytest.fixture()
def variety(app, team):
    """Una tarea de cada clase y el número de sus dos proyectos."""
    with app.app_context():
        project = team_project(team, "sup", members=("tec", "tec2"))
        other = new_project(team, "tec", nombre="Otro")
        new_task(team, project, "Mía", to=("tec",), **on(9))
        new_task(team, project, "De otra persona", to=("tec2",), **on(10))
        move(team, new_task(team, project, "Hecha", to=("tec",), **on(11)))
        new_task(
            team, project, "Hito", tipo_id=milestone_type(), fecha_fin="2026-11-12"
        )
        new_task(team, other, "Del otro", to=("tec",), **on(13))

        return project.public_id, other.public_id


@pytest.mark.parametrize(
    ("chosen", "expected"),
    [
        ({"tareas", "hitos", "hechas"}, ["Mía", "De otra persona", "Hecha", "Hito", "Del otro"]),
        ({"tareas", "hechas"}, ["Mía", "De otra persona", "Hecha", "Del otro"]),
        ({"hitos", "hechas"}, ["Hito"]),
        ({"tareas", "hitos"}, ["Mía", "De otra persona", "Hito", "Del otro"]),
        ({"tareas", "hitos", "hechas", "mias"}, ["Mía", "Hecha", "Del otro"]),
        (set(), []),
    ],
)
def test_each_layer_shows_or_hides_its_own(app, team, variety, chosen, expected):
    with app.app_context():
        user = who(team, "tec")
        save_layers(user, chosen, listed=(), shown=())
        db.session.commit()

        assert titles(user) == expected
        # Los proyectos de la lista no dependen de las capas: si no, no se podría volver.
        assert len(load_calendar(user, MONTH, TODAY).projects) == 2


def test_a_hidden_project_stays_hidden_and_a_new_one_is_seen(app, team, variety):
    first, second = variety

    with app.app_context():
        user = who(team, "tec")
        every = calendar.LAYER_LABELS.keys() - {"mias"}
        save_layers(user, every, listed=(first, second), shown=(second,))
        db.session.commit()
        assert titles(user) == ["Del otro"]

        # Un mes en que ese proyecto no estaba en la lista no decide sobre él.
        save_layers(user, every, listed=(second,), shown=(second,))
        db.session.commit()
        assert calendar.layers_of(user).ocultos == {first}

        new_task(team, new_project(team, "tec", nombre="Nuevo"), "Nueva", **on(13))
        assert titles(user) == ["Del otro", "Nueva"]


def test_only_projects_the_person_can_see_are_remembered(app, team, variety):
    with app.app_context():
        other = new_project(team, "tec2", nombre="Ajeno")
        user = who(team, "tec")
        save_layers(user, (), listed=(other.public_id, 999_999, variety[0]), shown=())

        assert calendar.layers_of(user).ocultos == {variety[0]}


def test_whoever_chose_nothing_sees_everything(app, team):
    with app.app_context():
        assert calendar.layers_of(who(team, "tec")) == Layers()


# --- La página -------------------------------------------------------------------------------


def test_the_page_shows_the_month_and_the_week(client, app, team, variety):
    login(client, team["tec"])
    page = client.get("/calendar?fecha=2026-11-20")
    told = plain_text(page)

    assert "Noviembre 2026" in told
    assert "Mía" in told and "Hito" in told
    assert "P-" in told and "Otro" in told

    html = text(page)
    # Fuera de hoy, las flechas y los enlaces llevan su fecha.
    assert 'href="/calendar?fecha=2026-10-31"' in html
    assert 'href="/calendar?fecha=2026-12-01"' in html
    assert 'href="/calendar?vista=semana&amp;fecha=2026-11-01"' in html

    told = plain_text(client.get("/calendar?vista=semana&fecha=2026-11-11"))
    assert "9 al 15 de noviembre de 2026" in told


@pytest.mark.parametrize(
    "query",
    [
        "?fecha=ayer&vista=siglo",
        "?fecha=1900-01-01",
        "?fecha=9998-12-31",
        "?vista=semana&fecha=1900-01-01",
        "?vista=semana&fecha=9998-12-31",
    ],
)
def test_strange_dates_do_not_break_it(client, team, query):
    login(client, team["tec"])

    assert client.get(f"/calendar{query}").status_code == 200


def test_the_layers_are_saved_and_return_to_the_same_days(client, app, team, variety):
    login(client, team["tec"])
    here = "/calendar?vista=semana&fecha=2026-11-11"
    answer = client.post(
        "/calendar/layers",
        data={
            "volver": here,
            "capa": ["tareas", "inventada"],
            "listado": [*variety, "x"],
            "proyecto": variety[1],
        },
    )

    assert (answer.status_code, answer.location) == (302, here)

    with app.app_context():
        assert db.session.get(User, team["tec"]["id"]).capas_calendario == {
            "tareas": True,
            "hitos": False,
            "mias": False,
            "hechas": False,
            "ocultos": [variety[0]],
        }

    told = plain_text(client.get(here))
    assert "Del otro" in told and "De otra persona" not in told

    # A otra página no se vuelve.
    answer = client.post("/calendar/layers", data={"volver": "https://otro.sitio/calendar"})
    assert answer.location == "/calendar"
    assert "Lo que elegiste mostrar no tiene nada" in plain_text(client.get(here))


def test_a_change_from_the_panel_returns_to_the_calendar(client, app, team, variety):
    login(client, team["tec"])
    here = "/calendar?fecha=2026-11-20"
    number = re.search(r'data-open-task="(\d+)"', text(client.get(here))).group(1)
    page = client.get(
        f"/tasks/{number}/panel",
        query_string={"volver": here},
        headers={"X-TicketNode-Fetch": "1"},
    )

    assert f'value="{here}#tarea-{number}"' in text(page)


def test_without_the_module_there_is_no_calendar(client, app, team):
    login(client, team["tec"])
    assert "Calendario" in plain_text(client.get("/dashboard"))

    app.config["PROJECTS_ENABLED"] = False

    assert client.get("/calendar").status_code == 404
    assert client.post("/calendar/layers").status_code == 404
    assert "Calendario" not in plain_text(client.get("/dashboard"))


def test_more_tasks_do_not_mean_more_queries(client, app, team, variety):
    login(client, team["tec"])

    def count() -> int:
        with app.app_context(), QueryCounter() as counter:
            assert client.get("/calendar?fecha=2026-11-20").status_code == 200

        return counter.count

    count()
    before = count()

    with app.app_context():
        project = load_project(variety[0])

        for number in range(12):
            new_task(team, project, f"Más {number}", to=("tec", "tec2"), by="sup", **on(16, 20))

        new_task(team, new_project(team, "tec", nombre="Tercero"), "De otro", **on(17))

    assert count() == before


def test_too_many_tasks_are_cut_and_told(client, app, team, variety, monkeypatch):
    monkeypatch.setattr(calendar, "MAX_SHOWN", 3)

    with app.app_context():
        found = load_calendar(who(team, "tec"), MONTH, TODAY)

        assert found.cut
        assert sum(len(week.bars) for week in found.weeks) == 3
