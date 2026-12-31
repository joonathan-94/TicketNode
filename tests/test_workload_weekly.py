"""La carga por semana, sin pantallas (docs/06, RN-230 a RN-232): qué cuenta, cómo se reparte y quién
la ve. Las pantallas y los avisos al asignar están en `test_workload_weekly_screens.py`."""

from datetime import date, time, timedelta
from decimal import Decimal

import pytest

from src.ticketnode.absences.queries import managed_people_condition
from src.ticketnode.extensions import db
from src.ticketnode.models import (
    Ausencia,
    DayPart,
    Grupo,
    TaskCategory,
    User,
)
from src.ticketnode.projects.service import ACTIONS, change_state, set_archived
from src.ticketnode.security import can_view_load_of
from src.ticketnode.sla.work_calendar import Holiday, save_work_calendar
from src.ticketnode.tasks.workdays import Workdays
from src.ticketnode.tickets.assignment import assign_technician
from src.ticketnode.workload.weekly import (
    WEEKS,
    Level,
    LoadFilters,
    Week,
    WeekLoad,
    coming_weeks,
    list_load_groups,
    list_people,
    load_of,
    person_in_charge,
    short_hours,
)
from src.ticketnode.worktime import Franja
from tests import group_helpers, project_helpers
from tests.group_helpers import with_member
from tests.project_helpers import new_project, team_project, who
from tests.task_helpers import MONDAY, milestone_type, move, new_task
from tests.test_pages_smoke import QueryCounter
from tests.ticket_helpers import make_ticket, ticket_by_public_id

people = group_helpers.people
team = project_helpers.team

# La jornada del calendario por defecto: de lunes a viernes, 9 horas al día.
DAY, WEEK = 9, 45


@pytest.fixture()
def world(app, team):
    with app.app_context():
        yield team


@pytest.fixture()
def project(world):
    """De Diego (`tec`), con Valentina (`tec2`)."""
    return new_project(world, "tec", members=("tec2",))


def at(offset) -> str:
    return str(MONDAY + timedelta(days=offset))


def load(team, key="tec", *, by="admin", today=MONDAY):
    return load_of([who(team, key)], who(team, by), today)[0]


def tasks_by_week(team, key="tec", **options) -> list[float]:
    """Las horas de tareas de cada semana, se vea o no su proyecto."""
    return [float(week.tasks + week.others) for week in load(team, key, **options).weeks]


def weeks(*hours) -> list[float]:
    return pytest.approx([*hours, *[0] * (WEEKS - len(hours))])


def absent(team, key, first, last=None, part=DayPart.COMPLETA):
    person = team[key]["id"]
    db.session.add(
        Ausencia(
            usuario_id=person,
            motivo="VACACIONES",
            fecha_inicio=MONDAY + timedelta(days=first),
            fecha_fin=MONDAY + timedelta(days=first if last is None else last),
            jornada=part.value,
            usuario_creacion_id=person,
        )
    )
    db.session.commit()


# --- Las tareas -------------------------------------------------------------------------------


def test_the_hours_of_a_task_are_spread_over_its_working_days(world, project):
    # Del jueves al martes: dos días esta semana y dos la siguiente. El fin de semana no cuenta.
    new_task(world, project, to=("tec",), fecha_inicio=at(3), fecha_fin=at(8), estimacion="8")

    assert tasks_by_week(world) == weeks(4, 4)


def test_the_people_in_charge_share_the_hours(world, project):
    new_task(world, project, to=("tec", "tec2"), fecha_fin=at(1), estimacion="9")

    assert tasks_by_week(world, "tec") == weeks(4.5)
    assert tasks_by_week(world, "tec2") == weeks(4.5)


def test_only_what_is_left_counts(world, project):
    task = new_task(world, project, to=("tec",), fecha_fin=at(1), estimacion="10")
    task.avance = 70
    db.session.commit()

    assert tasks_by_week(world) == weeks(3)


def test_a_late_task_counts_from_now(world, project):
    new_task(world, project, to=("tec",), fecha_inicio=at(-10), fecha_fin=at(-5), estimacion="6")

    assert tasks_by_week(world) == weeks(6)
    assert load(world).tasks[0].late is True


def test_a_task_under_way_spreads_over_the_days_that_remain(world, project):
    # Empezó la semana pasada; hoy es viernes y termina el lunes: un día en cada semana.
    new_task(world, project, to=("tec",), fecha_inicio=at(0), fecha_fin=at(7), estimacion="8")

    assert tasks_by_week(world, today=MONDAY + timedelta(days=4)) == weeks(4, 4)


def test_a_task_on_a_weekend_counts_on_the_next_working_day(world, project):
    new_task(world, project, to=("tec",), fecha_inicio=at(5), fecha_fin=at(6), estimacion="4")

    assert tasks_by_week(world) == weeks(0, 4)


def test_what_falls_after_the_last_week_is_left_out(world, project):
    new_task(world, project, to=("tec",), fecha_fin=at(7 * WEEKS), estimacion="4", fecha_inicio=at(7 * WEEKS))

    assert tasks_by_week(world) == weeks(0)


def test_what_cannot_be_put_in_a_week_is_told_apart(world, project):
    new_task(world, project, "Sin fechas", to=("tec",), estimacion="5")
    new_task(world, project, "Sin horas", to=("tec",), fecha_fin=at(1))
    own = load(world)

    assert tasks_by_week(world) == weeks(0)
    assert (own.undated_hours, own.without_hours, len(own.tasks)) == (5, 1, 2)


def test_points_are_not_hours(world):
    scrum = new_project(world, "tec", metodologia="SCRUM")
    new_task(world, scrum, to=("tec",), fecha_fin=at(1), estimacion="8")
    own = load(world)

    assert tasks_by_week(world) == weeks(0)
    assert (own.tasks[0].hours, own.without_hours) == (None, 1)


def test_a_task_with_subtasks_does_not_count_twice(world, project):
    parent = new_task(world, project, "Madre", to=("tec",), estimacion="20", fecha_fin=at(2))
    child = new_task(world, project, "Hija", to=("tec",), parent=parent, estimacion="3", fecha_fin=at(2))

    assert [task.title for task in load(world).tasks] == ["Hija"]

    # Con todas sus subtareas canceladas, el trabajo vuelve a ser el suyo.
    move(world, child, TaskCategory.CANCELADA)
    assert [task.title for task in load(world).tasks] == ["Madre"]


def test_milestones_and_finished_tasks_do_not_count(world, project):
    new_task(world, project, "Hito", to=("tec",), fecha_fin=at(1), tipo_id=milestone_type())
    done = new_task(world, project, "Hecha", to=("tec",), fecha_fin=at(1), estimacion="4")
    move(world, done)

    assert load(world).tasks == []


@pytest.mark.parametrize("action", ["pause", "complete", "cancel"])
def test_only_projects_at_work_count(world, project, action):
    new_task(world, project, to=("tec",), fecha_fin=at(1), estimacion="4")
    assert tasks_by_week(world) == weeks(4)

    for name in ("start", action):
        change_state(project, ACTIONS[name], actor=who(world, "tec"), reason="Ya no hace falta")

    db.session.commit()
    assert load(world).tasks == []


def test_an_archived_project_does_not_count(world, project):
    new_task(world, project, to=("tec",), fecha_fin=at(1), estimacion="4")
    set_archived(project, True, actor=who(world, "tec"))
    db.session.commit()

    assert load(world).tasks == []


def test_with_the_module_off_only_tickets_count(app, world, project):
    new_task(world, project, to=("tec",), fecha_fin=at(1), estimacion="4")
    app.config["PROJECTS_ENABLED"] = False

    assert load(world).tasks == []


# --- Los tickets ------------------------------------------------------------------------------


@pytest.fixture()
def tickets(app, catalog, team):
    """Dos tickets activos de Diego y uno de Valentina."""
    numbers = [make_ticket(app, catalog, team["req"]["id"]) for _ in range(3)]

    with app.app_context():
        for number, key in zip(numbers, ("tec", "tec", "tec2"), strict=True):
            assign_technician(ticket_by_public_id(number), team[key]["id"], actor=who(team, "admin"))

        db.session.commit()

    return numbers


def test_each_active_ticket_adds_its_hours(app, tickets, world):
    own = load(world)
    assert (own.tickets, float(own.weeks[0].tickets), own.weeks[1].tickets) == (2, 4, 0)

    # Cinco días laborales desde un jueves: dos esta semana y tres la otra.
    thursday = load(world, today=MONDAY + timedelta(days=3)).weeks
    assert [float(week.tickets) for week in thursday[:3]] == pytest.approx([1.6, 2.4, 0])

    app.config["WORKLOAD_HOURS_PER_TICKET"] = 0
    own = load(world)
    assert (own.tickets, own.weeks[0].total, own.weeks[0].level) == (2, 0, Level.LIBRE)


# --- Las horas disponibles --------------------------------------------------------------------


def test_the_first_week_starts_today_or_the_next_working_day(world):
    days = Workdays()

    assert coming_weeks(MONDAY, days)[0] == Week(MONDAY, MONDAY + timedelta(days=6))
    wednesday = MONDAY + timedelta(days=2)
    assert coming_weeks(wednesday, days)[0] == Week(wednesday, MONDAY + timedelta(days=6))
    # Un sábado, la primera es la que viene, entera.
    saturday = coming_weeks(MONDAY + timedelta(days=5), days)
    assert saturday[0] == Week(MONDAY + timedelta(days=7), MONDAY + timedelta(days=13))
    assert (len(saturday), saturday[0].partial, saturday[0].monday) == (WEEKS, False, saturday[0].first)


def test_the_hours_come_from_the_work_calendar(world):
    assert [week.available for week in load(world).weeks] == [WEEK] * WEEKS
    assert load(world, today=MONDAY + timedelta(days=3)).weeks[0].available == 2 * DAY

    # Solo las mañanas de lunes y martes, y el primer martes es feriado.
    save_work_calendar(
        actor=who(world, "admin"),
        base_version=0,
        zone_name="America/Santiago",
        franjas=[Franja(day, time(9), time(13)) for day in (0, 1)],
        holidays=[Holiday(MONDAY + timedelta(days=1), "Feriado de prueba")],
    )
    db.session.commit()
    assert [week.available for week in load(world).weeks[:2]] == [4, 8]


def test_an_absence_takes_its_hours_away(world):
    absent(world, "tec", 0, 1)
    absent(world, "tec", 2, part=DayPart.MANANA)
    absent(world, "tec", 7, 13)
    # El fin de semana no resta nada.
    absent(world, "tec", 19, 20)
    own = load(world)

    assert [float(week.available) for week in own.weeks[:4]] == [22.5, 0, 45, 45]
    assert [week.away for week in own.weeks[:3]] == [True, True, False]
    assert own.weeks[1].level == Level.AUSENTE
    assert load(world, "tec2").weeks[0].available == WEEK


def test_morning_and_afternoon_make_a_whole_day(world):
    absent(world, "tec", 0, part=DayPart.MANANA)
    absent(world, "tec", 0, part=DayPart.TARDE)

    assert load(world).weeks[0].available == WEEK - DAY


@pytest.mark.parametrize(
    ("working", "available", "total", "level"),
    [
        (45, 45, 0, Level.LIBRE),
        (45, 45, 36, Level.CON_ESPACIO),
        (45, 45, "36.1", Level.COMPLETA),
        (45, 45, 45, Level.COMPLETA),
        (45, 45, "45.1", Level.EXCEDIDA),
        (45, 9, 10, Level.EXCEDIDA),
        (45, 0, 0, Level.AUSENTE),
        (45, 0, 3, Level.AUSENTE_CON_TRABAJO),
        (0, 0, 0, Level.SIN_JORNADA),
    ],
)
def test_the_level_of_a_week(working, available, total, level):
    week = Week(MONDAY, MONDAY + timedelta(days=6))
    found = WeekLoad(week, Decimal(working), Decimal(available), tasks=Decimal(total))

    assert found.level == level
    assert found.label and found.tone


def test_hours_are_shown_with_one_decimal_at_most():
    assert [short_hours(Decimal(value)) for value in ("4", "4.50", "3.333", "0.05")] == ["4", "4,5", "3,3", "0,1"]


# --- Quién la ve ------------------------------------------------------------------------------


@pytest.fixture()
def supervised(world):
    """Marcela (`sup`) supervisa a Diego (`tec`)."""
    with_member(world, db.session.get(Grupo, world["group_id"]))

    return world


def test_a_hidden_project_only_gives_its_hours(supervised, world, project):
    """El proyecto privado de Diego: Marcela lo supervisa a él, pero no ve el proyecto."""
    new_task(world, project, "Secreto", to=("tec",), fecha_fin=at(1), estimacion="6")
    new_task(world, project, "Sin horas", to=("tec",), fecha_fin=at(1))

    own = load(world, by="tec")
    assert (own.weeks[0].tasks, own.weeks[0].others, own.hidden_without_hours) == (6, 0, 0)

    seen = load(world, by="sup")
    assert (seen.weeks[0].tasks, seen.weeks[0].others, seen.weeks[0].total) == (0, 6, 6)
    assert (seen.visible_tasks, seen.hidden_without_hours) == ([], 1)
    # Ni el título, ni el número, ni el proyecto salen de la consulta.
    assert {(t.title, t.number, t.project, t.project_number) for t in seen.tasks} == {(None,) * 4}


def test_the_policy_and_the_query_agree(supervised):
    everyone = db.session.scalars(db.select(User)).all()

    for viewer in everyone:
        allowed = set(db.session.scalars(db.select(User).where(managed_people_condition(viewer))))
        assert allowed == {person for person in everyone if can_view_load_of(viewer, person)}

        for person in everyone:
            assert (person_in_charge(viewer, person.id) == person) == (person in allowed)


def names(team, key, **filters) -> list[str]:
    return [person.username for person in list_people(who(team, key), LoadFilters(**filters)).items]


def test_each_role_lists_its_own_people_in_alphabetical_order(supervised, world):
    assert names(world, "tec") == ["tec1"]
    assert names(world, "tec2") == ["tec2"]
    assert names(world, "sup") == ["sup1", "tec1"]
    assert names(world, "sup2") == ["sup2"]
    # Admin, Fuentes, Pizarro, Rojas y Soto. Nunca un Solicitante.
    assert names(world, "admin") == ["admin1", "sup2", "tec2", "sup1", "tec1"]
    assert [group.id for group in list_load_groups(who(world, "sup"))] == [world["group_id"]]
    assert list_load_groups(who(world, "sup2")) == []


def test_the_filters(supervised, world):
    project = team_project(world, members=("tec2",))

    assert names(world, "admin", text="diego s") == ["tec1"]
    assert names(world, "admin", text="100%") == []
    assert names(world, "admin", group_id=world["group_id"]) == ["tec1"]
    assert names(world, "admin", project=project) == ["tec2", "sup1"]
    assert LoadFilters("a", 3, project).params() == {"q": "a", "grupo": 3, "proyecto": project.public_id}


def test_more_people_do_not_cost_more_queries(world, project):
    new_task(world, project, to=("tec", "tec2"), fecha_fin=at(1), estimacion="6")
    everyone = [who(world, key) for key in ("tec", "tec2", "sup", "admin")]
    viewer = who(world, "admin")

    def cost(some):
        with QueryCounter() as counter:
            load_of(some, viewer, MONDAY)

        return counter.count

    # La primera vez se lee la configuración.
    cost(everyone[:1])
    assert cost(everyone) == cost(everyone[:1])
    assert load_of([], viewer, MONDAY) == []


def test_the_week_of_a_year_change(world):
    assert coming_weeks(date(2026, 12, 30), Workdays())[0].last == date(2027, 1, 3)
