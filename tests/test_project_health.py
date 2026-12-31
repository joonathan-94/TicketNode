"""La salud que TicketNode calcula de un proyecto (docs/06, RN-235): los umbrales, qué tareas cuentan y
cuándo no se calcula. Lo que cuenta quien lo gestiona está en `test_project_status.py`."""

from datetime import date, timedelta

import pytest

from src.ticketnode import settings
from src.ticketnode.configuration import save_setting
from src.ticketnode.extensions import db
from src.ticketnode.models import ProjectHealth, ProjectState, Proyecto, TaskCategory
from src.ticketnode.projects import health as health_module
from src.ticketnode.projects.baselines import compare, save_baseline, saved_ends
from src.ticketnode.projects.health import (
    NO_DATES,
    NOT_RUNNING,
    health_of,
    project_health,
)
from src.ticketnode.projects.service import ACTIONS, change_state, set_archived
from src.ticketnode.tasks.progress import ProjectProgress, TaskNode, project_progress
from src.ticketnode.tasks.workdays import Workdays
from tests import group_helpers, project_helpers
from tests.project_helpers import new_project, who
from tests.task_helpers import milestone_type, move, new_task, update
from tests.test_pages_smoke import QueryCounter

people = group_helpers.people
team = project_helpers.team

# Un lunes. La semana siguiente no tiene feriados.
TODAY = date(2026, 11, 9)
ON_TIME, AT_RISK, LATE = ProjectHealth


@pytest.fixture()
def ctx(app, team):
    with app.app_context():
        yield team


def day(offset: int) -> str:
    return (TODAY + timedelta(days=offset)).isoformat()


def running(team, **changes) -> Proyecto:
    project = new_project(team, "tec", **changes)
    change_state(project, ACTIONS["start"], actor=who(team, "tec"), reason=None)
    db.session.commit()

    return project


def health(project, today=TODAY):
    return project_health(project, project_progress(project), today)


# --- Los umbrales, con tareas inventadas ------------------------------------------------------


def judged(monkeypatch, *, pending=1, overdue=0, done=0, drift=None, end=None, today=TODAY):
    """La salud de un proyecto en curso con esas tareas y ese atraso frente a su línea base."""
    ends = [TODAY - timedelta(days=1)] * overdue + [TODAY] * (pending - overdue)
    nodes = [
        TaskNode(i, None, TaskCategory.POR_HACER, False, 0, None, finish)
        for i, finish in enumerate(ends)
    ] + [
        TaskNode(1000 + i, None, TaskCategory.HECHA, False, 0, None, TODAY - timedelta(days=5))
        for i in range(done)
    ]
    monkeypatch.setattr(health_module, "saved_ends", lambda projects: {})
    monkeypatch.setattr(health_module, "days_between_ends", lambda *_args: drift)
    project = Proyecto(id=1, estado=ProjectState.EN_CURSO.value, fecha_fin=end)

    return health_of([project], {1: ProjectProgress(nodes, lambda *_: 1)}, today, Workdays())[1]


@pytest.mark.parametrize(
    ("pending", "overdue", "level"),
    [
        (20, 0, ON_TIME),
        (21, 2, ON_TIME),
        (20, 2, AT_RISK),  # Exactamente el 10 %.
        (21, 5, AT_RISK),
        (20, 5, LATE),  # Exactamente el 25 %.
        (1, 1, LATE),
        (0, 0, ON_TIME),
    ],
)
def test_the_share_of_overdue_tasks(ctx, monkeypatch, pending, overdue, level):
    # Las hechas no diluyen el porcentaje.
    found = judged(monkeypatch, pending=pending, overdue=overdue, done=50)

    assert (found.level, found.pending, found.overdue) == (level, pending, overdue)


@pytest.mark.parametrize(
    ("drift", "level", "words"),
    [
        (None, ON_TIME, None),
        (-4, ON_TIME, "Termina 4 días laborales antes de lo que decía su última línea base."),
        (0, ON_TIME, "Termina cuando decía su última línea base."),
        (1, ON_TIME, "Termina un día laboral después de lo que decía su última línea base."),
        (2, ON_TIME, "Termina 2 días laborales después de lo que decía su última línea base."),
        (3, AT_RISK, "Termina 3 días laborales después de lo que decía su última línea base."),
        (9, AT_RISK, "Termina 9 días laborales después de lo que decía su última línea base."),
        (10, LATE, "Termina 10 días laborales después de lo que decía su última línea base."),
    ],
)
def test_the_days_since_the_last_baseline(ctx, monkeypatch, drift, level, words):
    found = judged(monkeypatch, drift=drift)

    assert found.level == level
    assert found.reasons == ("Ninguna tarea vencida.", *([words] if words else []))


def test_the_worst_sign_decides_and_all_are_told(ctx, monkeypatch):
    found = judged(monkeypatch, pending=20, overdue=2, drift=12)

    assert found.level == LATE
    assert found.reasons[0] == "2 de 20 tareas sin terminar están vencidas."

    # El término previsto cuenta desde el día siguiente.
    assert judged(monkeypatch, end=TODAY).level == ON_TIME
    late = judged(monkeypatch, end=TODAY - timedelta(days=1))
    assert (late.level, late.reasons[0]) == (LATE, "Debía terminar el 08-11-2026.")


@pytest.mark.parametrize(
    ("pending", "overdue", "words"),
    [
        (0, 0, "No quedan tareas sin terminar."),
        (1, 1, "La única tarea sin terminar está vencida."),
        (4, 1, "1 de 4 tareas sin terminar está vencida."),
    ],
)
def test_how_the_overdue_ones_are_told(ctx, monkeypatch, pending, overdue, words):
    assert judged(monkeypatch, pending=pending, overdue=overdue, done=1).reasons == (words,)


def test_the_administrator_moves_the_limits(ctx, monkeypatch):
    save_setting(settings.PROJECT_LATE_OVERDUE_PERCENT, 60, actor=who(ctx, "admin"))
    save_setting(settings.PROJECT_RISK_OVERDUE_PERCENT, 50, actor=who(ctx, "admin"))
    save_setting(settings.PROJECT_RISK_DRIFT_DAYS, 1, actor=who(ctx, "admin"))

    assert judged(monkeypatch, pending=20, overdue=9).level == ON_TIME
    assert judged(monkeypatch, pending=20, overdue=10).level == AT_RISK
    assert judged(monkeypatch, drift=1).level == AT_RISK


# --- Qué cuenta, con tareas de verdad ---------------------------------------------------------


def test_which_tasks_count(ctx):
    project = running(ctx)
    phase = new_task(ctx, project, "Fase")
    late = new_task(ctx, project, "Medir", fecha_fin=day(-1), parent=phase)
    new_task(ctx, project, "Cablear", fecha_fin=day(0), parent=phase)
    new_task(ctx, project, "Sin fecha")
    # Un hito que no se cumplió también está vencido.
    goal = new_task(ctx, project, "Entrega", tipo_id=milestone_type(), fecha_fin=day(-2))
    # Las hechas y las canceladas, no.
    for title, category in (("Hecha", TaskCategory.HECHA), ("Fuera", TaskCategory.CANCELADA)):
        move(ctx, new_task(ctx, project, title, fecha_fin=day(-3)), category)

    # La fase no cuenta: contaría dos veces a «Medir».
    assert (health(project).pending, health(project).overdue) == (4, 2)

    move(ctx, late)
    move(ctx, goal)
    assert (health(project).pending, health(project).overdue) == (2, 0)


def test_the_last_baseline_is_the_one_that_counts(ctx):
    project = running(ctx)
    task = new_task(ctx, project, fecha_inicio=day(0), fecha_fin=day(1))

    assert health(project).reasons == ("Ninguna tarea vencida.",)

    save_baseline(project, None, actor=who(ctx, "tec"))
    db.session.commit()
    update(ctx, task, fecha_fin=day(4))
    assert health(project).level == AT_RISK

    # Con un plan nuevo aprobado, se mide contra ese.
    baseline = save_baseline(project, "Plan nuevo", actor=who(ctx, "tec"))
    db.session.commit()
    assert health(project).level == ON_TIME

    # Lo mismo que muestra el Gantt al comparar.
    update(ctx, task, fecha_fin=day(9))
    nodes, workdays = project_progress(project).nodes, Workdays()
    compared = compare(baseline, nodes, workdays)
    assert saved_ends([project]) == {project.id: compared.end_before}
    assert f"Termina {compared.end_days} días laborales después" in health(project).reasons[1]


def test_without_dates_it_does_not_guess(ctx):
    project = running(ctx)
    new_task(ctx, project)

    assert (health(project).level, health(project).reasons) == (None, (NO_DATES,))

    new_task(ctx, project, "Con fecha", fecha_fin=day(3))
    assert health(project).level == ON_TIME


def test_only_a_running_project_has_it(ctx):
    project = new_project(ctx, "tec")
    new_task(ctx, project, fecha_fin=day(-1))
    assert (health(project).level, health(project).reasons) == (None, (NOT_RUNNING,))

    for slug, level in (("start", LATE), ("pause", None), ("resume", LATE)):
        change_state(project, ACTIONS[slug], actor=who(ctx, "tec"), reason=None)
        db.session.commit()
        assert health(project).level == level, slug

    set_archived(project, True, actor=who(ctx, "tec"))
    db.session.commit()
    assert health(project).level is None


def test_many_projects_cost_the_same_as_one(ctx):
    projects = [running(ctx, nombre=f"Proyecto {i}") for i in range(4)]

    for project in projects:
        new_task(ctx, project, fecha_fin=day(-1))
        save_baseline(project, None, actor=who(ctx, "tec"))

    db.session.commit()
    progress = {project.id: project_progress(project) for project in projects}
    counts = []

    # La primera lee además la configuración.
    for some in (projects, projects[:1], projects):
        db.session.expire_all()
        [project.id for project in some]
        workdays = Workdays()

        with QueryCounter() as counter:
            found = health_of(some, progress, TODAY, workdays)

        assert {item.level for item in found.values()} == {LATE}
        counts.append(counter.count)

    assert counts[1] == counts[2]
