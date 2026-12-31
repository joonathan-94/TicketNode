"""El tiempo de ciclo, el de entrega y el flujo acumulado (docs/06, RN-221 a RN-224)."""

from collections import Counter
from datetime import date, timedelta

import pytest
from sqlalchemy import func, update

from src.ticketnode.extensions import db
from src.ticketnode.models import (
    EstadoTareaProyecto,
    ProjectEvent,
    ProjectHistory,
    Tarea,
    TaskCategory,
    TipoTarea,
)
from src.ticketnode.projects.flow_charts import (
    cycle_chart,
    flow_chart,
    group_name,
    weekly,
)
from src.ticketnode.projects.flow_metrics import (
    CYCLE_GROUPS,
    SHOWN_RUNNING,
    Durations,
    FlowDay,
    project_flow,
)
from src.ticketnode.projects.sprint_charts import HEIGHT
from src.ticketnode.seeds import seed_demo_projects
from src.ticketnode.seeds.demo_projects_data import NETWORK, NETWORK_HISTORY, PORTAL
from src.ticketnode.tasks.views import TaskFilters, board_lanes
from src.ticketnode.tasks.workdays import Workdays
from tests import group_helpers, project_helpers, test_seed_demo_projects
from tests.conftest import NOW
from tests.project_helpers import new_project, who
from tests.task_helpers import move, new_task
from tests.test_sprint_metrics import noon

people = group_helpers.people
team = project_helpers.team
loaded = test_seed_demo_projects.loaded

TODO, DOING, DONE = TaskCategory.POR_HACER, TaskCategory.EN_CURSO, TaskCategory.HECHA
# Un lunes sin feriados cerca.
MONDAY = date(2026, 10, 19)


def day(offset: int) -> date:
    return MONDAY + timedelta(days=offset)


class Teller:
    """Hace lo mismo que la aplicación, pero fechado el día que se le diga."""

    def __init__(self, team, project):
        self.team, self.project = team, project
        self.tasks = {}

    def task(self, title, *moves, created=0, **changes):
        """`moves` son los cambios de estado: el día y la categoría."""
        self.tasks[title] = task = new_task(self.team, self.project, title, **changes)
        self.happened(created)

        for offset, category in moves:
            move(self.team, task, category)
            self.happened(offset)

        return task

    def happened(self, offset):
        # `new_task` y `move` confirman: se fecha lo último que quedó en el historial.
        entry = db.session.scalar(db.select(ProjectHistory).order_by(ProjectHistory.id.desc()))
        db.session.execute(
            update(ProjectHistory)
            .where(ProjectHistory.fecha_hora == entry.fecha_hora)
            .values(fecha_hora=noon(day(offset)))
        )
        db.session.commit()

    def flow(self, today, period=90):
        db.session.expire_all()

        return project_flow(self.project, period, today=day(today), workdays=Workdays())


@pytest.fixture()
def tell(app, team):
    with app.app_context():
        yield Teller(team, new_project(team, "tec", members=("tec2",), metodologia="KANBAN"))


def counts(flow) -> list[tuple[int, int, int]]:
    return [(d.waiting, d.running, d.done) for d in flow.days]


# --- Los tiempos -----------------------------------------------------------------------------


def test_the_times_count_workdays_and_the_first_one_counts(tell):
    # De lunes a martes de la semana siguiente: el fin de semana no cuenta.
    tell.task("Larga", (1, DOING), (8, DONE))
    tell.task("Corta", (2, DOING), (2, DONE))
    flow = tell.flow(9)

    assert flow.cycle.days == [1, 6]
    assert flow.delivery.days == [3, 7]
    assert (flow.cycle.half, flow.delivery.half, flow.finished) == (1, 3, 2)


def test_what_is_done_on_a_weekend_took_a_day(tell):
    tell.task("Sábado", (5, DOING), (6, DONE), created=5)

    assert tell.flow(7).cycle.days == [1]


def test_going_back_does_not_restart_the_count_and_reopening_extends_it(tell):
    tell.task("Volvió", (1, DOING), (2, TODO), (3, DOING), (4, DONE))
    tell.task("Se reabrió", (1, DOING), (2, DONE), (3, DOING), (4, DONE))

    assert tell.flow(4).cycle.days == [4, 4]


def test_moving_between_two_done_states_does_not_change_when_it_was_done(tell, team):
    task = tell.task("Uno", (1, DOING), (2, DONE))
    db.session.add(
        ProjectHistory(
            proyecto_id=tell.project.id,
            tarea_id=task.id,
            actor_usuario_id=who(team, "tec").id,
            tipo_evento=ProjectEvent.TAREA_ESTADO_CAMBIADO.value,
            valor_nuevo={"estado": "Publicada"},
            contexto={"categoria": "HECHA"},
            fecha_hora=noon(day(9)),
        )
    )
    db.session.commit()

    assert tell.flow(10).cycle.days == [2]


def test_one_that_skipped_the_work_only_counts_for_the_delivery(tell):
    tell.task("Directa", (3, DONE))
    flow = tell.flow(4)

    assert (flow.cycle.days, flow.delivery.days, flow.skipped) == ([], [4], 1)
    assert cycle_chart(flow.cycle) is None


def test_reopened_cancelled_and_milestones_are_not_finished_work(tell):
    tell.task("Reabierta", (1, DOING), (2, DONE), (3, DOING))
    tell.task("Cancelada", (1, DOING), (2, TaskCategory.CANCELADA))
    milestone = db.session.scalar(db.select(TipoTarea).where(TipoTarea.codigo == "HITO"))
    tell.task("Entrega", (2, DONE), tipo_id=str(milestone.id), fecha_fin="2026-10-21")
    flow = tell.flow(4)

    assert flow.finished == 0
    assert (flow.cycle.half, flow.delivery.usual, flow.per_week) == (None, None, None)
    assert counts(flow)[-1] == (0, 1, 0)


def test_a_task_with_subtasks_is_measured_by_them(tell):
    parent = tell.task("Madre")
    tell.task("Hija", (1, DOING), (2, DONE), parent=parent)

    assert tell.flow(2).finished == 1
    assert counts(tell.flow(2)) == [(1, 0, 0), (0, 1, 0), (0, 0, 1)]


def test_only_the_period_counts(tell):
    tell.task("Antigua", (1, DOING), (2, DONE))
    tell.task("Nueva", (38, DOING), (40, DONE))
    flow = tell.flow(42, period=30)

    assert (len(flow.days), flow.days[0].day) == (30, day(13))
    assert flow.finished == 1
    # La que ya estaba hecha no se dibuja: empieza en cero.
    assert counts(flow)[0] == (1, 0, 0)
    assert counts(flow)[-1] == (0, 0, 1)
    assert tell.flow(42).finished == 2


def test_a_finished_project_is_measured_until_its_last_day(tell):
    tell.task("Uno", (1, DOING), (2, DONE))
    tell.project.estado, tell.project.fecha_fin_real = "COMPLETADO", day(3)
    db.session.commit()

    assert tell.flow(200).days[-1].day == day(3)
    assert tell.flow(200).finished == 1


def test_a_project_without_tasks_has_no_flow(tell):
    assert tell.flow(0) is None


def test_durations_say_how_long_half_and_almost_all_take():
    few, many = Durations([1, 2, 9]), Durations([1, 1, 2, 2, 3, 3, 4, 5, 8, 30])

    assert (few.half, few.usual) == (2, None)
    assert (many.half, many.usual) == (3, 8)
    assert sum(amount for *_, amount in many.groups) == 10
    assert [amount for *_, amount in many.groups] == [2, 2, 2, 2, 1, 0, 1]
    assert [group_name(start, end) for start, end, _ in many.groups][-3:] == [
        "6 a 10 días",
        "11 a 20 días",
        "Más de 20 días",
    ]
    assert len(many.groups) == len(CYCLE_GROUPS) + 1


# --- El flujo acumulado ----------------------------------------------------------------------


def test_each_day_tells_how_many_were_in_each_stage(tell):
    tell.task("Uno", (1, DOING), (3, DONE))
    tell.task("Dos", (2, DOING), (2, TODO), (4, TaskCategory.CANCELADA), created=1)

    assert counts(tell.flow(5)) == [
        (1, 0, 0),
        (1, 1, 0),
        (1, 1, 0),
        (1, 0, 1),
        (0, 0, 1),
        (0, 0, 1),
    ]


def test_the_last_day_matches_the_board(loaded):
    """La historia, contada día a día, termina en lo que hay ahora."""
    for item in (NETWORK, PORTAL):
        project = test_seed_demo_projects.project(item)
        flow = project_flow(project, 90, today=NOW.date(), workdays=Workdays())
        someone = project.miembros_vigentes[0].usuario
        [lane] = board_lanes(project, TaskFilters(), user=someone, today=NOW.date(), editable=True)
        now = Counter()

        for column in lane.columns:
            now[column.state.categoria] += column.total

        last = flow.days[-1]
        assert last.waiting == now[TaskCategory.SIN_EMPEZAR] + now[TODO]
        assert last.running == now[DOING] == flow.running_total
        assert last.done == now[DONE] == flow.finished


def test_renaming_a_column_does_not_change_the_past(tell):
    tell.task("Uno", (1, DOING), (3, DONE))
    before = tell.flow(4)
    db.session.execute(update(EstadoTareaProyecto).values(nombre=EstadoTareaProyecto.nombre + " X"))
    db.session.commit()

    assert tell.flow(4) == before


def test_changes_saved_without_their_category_are_read_by_name(tell):
    tell.task("Uno", (1, DOING), (3, DONE))
    before = tell.flow(4)
    db.session.execute(update(ProjectHistory).values(contexto=None))
    db.session.commit()

    assert tell.flow(4) == before


def test_a_task_without_history_counts_since_it_was_created(tell):
    tell.task("Uno")
    db.session.execute(db.delete(ProjectHistory))
    db.session.commit()
    created = tell.tasks["Uno"].fecha_creacion.date()
    flow = project_flow(tell.project, 30, today=created, workdays=Workdays())

    assert counts(flow) == [(1, 0, 0)]


# --- Lo que está en curso --------------------------------------------------------------------


def test_the_oldest_come_first_and_the_slow_ones_are_marked(tell):
    for number in range(5):
        tell.task(f"Hecha {number}", (1, DOING), (2, DONE))

    tell.task("Lenta", (1, DOING))
    tell.task("Reciente", (3, DOING))
    flow = tell.flow(4)

    assert flow.cycle.usual == 2
    assert [(r.task.titulo, r.days, r.slow) for r in flow.running] == [
        ("Lenta", 4, True),
        ("Reciente", 2, False),
    ]
    assert (flow.running_total, flow.slow_total) == (2, 1)


def test_with_few_finished_nothing_is_called_slow(tell):
    tell.task("Hecha", (1, DOING), (1, DONE))
    tell.task("Lenta", (1, DOING))

    assert tell.flow(30).slow_total == 0


def test_only_some_of_the_running_ones_are_listed(tell):
    for number in range(SHOWN_RUNNING + 2):
        tell.task(f"Tarea {number}", (1, DOING))

    flow = tell.flow(2)
    assert (len(flow.running), flow.running_total) == (SHOWN_RUNNING, SHOWN_RUNNING + 2)


def test_the_age_in_the_column_is_not_the_age_of_the_work(tell):
    tell.task("Ida y vuelta", (1, DOING), (2, TODO), (3, DOING))
    [running] = tell.flow(4).running

    assert (running.days, running.in_state) == (4, 2)


# --- En el tablero ---------------------------------------------------------------------------


def card_days(tell, team, today, *, editable=True) -> dict[str, int | None]:
    db.session.expire_all()
    lanes = board_lanes(
        tell.project, TaskFilters(), user=who(team, "tec"), today=day(today), editable=editable
    )

    return {c.task.titulo: c.days for column in lanes[0].columns for c in column.cards}


def test_the_board_tells_the_age_only_of_what_is_running(tell, team):
    tell.task("Esperando")
    tell.task("Haciendo", (1, DOING))
    tell.task("Lista", (1, DOING), (2, DONE))

    assert card_days(tell, team, 7) == {"Esperando": None, "Haciendo": 5, "Lista": None}
    assert card_days(tell, team, 7, editable=False)["Haciendo"] is None


# --- Los gráficos ----------------------------------------------------------------------------


def made(*days) -> object:
    class Told:
        pass

    told = Told()
    told.days = [FlowDay(day(n), *values) for n, values in enumerate(days)]

    return told


def test_the_stages_are_stacked_without_gaps():
    chart = flow_chart(made((3, 0, 0), (2, 1, 0), (1, 1, 2)))

    assert [layer.key for layer in chart.layers] == ["waiting", "running", "done"]
    assert [row["value"] for row in chart.points[-1]["rows"]] == ["1", "1", "2"]
    tops = [row["y"] for row in chart.points[-1]["rows"]]
    assert tops == sorted(tops)
    assert chart.points[0]["rows"][1]["y"] == HEIGHT
    # El borde de arriba de una etapa es el piso de la que está encima.
    assert f"100.0 {tops[1]}" in chart.layers[0].area
    assert f"100.0 {tops[1]}" in chart.layers[1].edge


def test_one_day_is_not_a_chart():
    assert flow_chart(made((3, 0, 0))) is None


@pytest.mark.parametrize("length", [2, 3, 7, 30, 180])
def test_the_dates_of_the_axis_never_repeat_nor_leave_the_chart(length):
    chart = flow_chart(made(*[(1, 0, 0)] * length))
    places = [x for x, _text in chart.x_labels]

    assert 1 <= len(places) <= 6
    assert len(set(places)) == len(places)
    assert 0 <= places[0] and places[-1] <= 100


def test_the_table_has_every_day_of_a_month_or_one_a_week():
    month, half_year = made(*[(1, 0, 0)] * 30).days, made(*[(1, 0, 0)] * 180).days

    assert weekly(month) == month[::-1]
    assert weekly(half_year)[0] == half_year[-1]
    assert len(weekly(half_year)) == 26


# --- La demostración -------------------------------------------------------------------------


def test_the_network_project_has_enough_to_read(loaded):
    flow = project_flow(
        test_seed_demo_projects.project(NETWORK), 90, today=NOW.date(), workdays=Workdays()
    )

    # Las que se repiten y ya se hicieron también cuentan; cuántas son depende del día de la carga.
    repeated = db.session.scalar(
        db.select(func.count(Tarea.fecha_fin_real)).where(Tarea.recurrente_id.is_not(None))
    )

    assert repeated and flow.finished == len(NETWORK_HISTORY) + 3 + repeated
    # Se marcaron como hechas sin pasar por *En curso*: no cambian lo que tarda una tarea.
    assert flow.skipped == repeated
    assert flow.cycle.usual and flow.slow_total == 1
    assert max(flow.cycle.days) > flow.cycle.usual


def test_a_project_loaded_before_gets_what_was_already_done(loaded):
    titles = [task.title for task in NETWORK_HISTORY]
    tasks = test_seed_demo_projects.by_title()
    # Como quedaba cargado antes de esta versión: sin esas tareas.
    for title in titles:
        tasks[title].titulo = f"Otra {title}"

    db.session.commit()
    again = seed_demo_projects(NOW)
    added = test_seed_demo_projects.by_title()

    assert again.tasks == len(titles)
    assert all(added[title].fecha_fin_real < NOW.date() for title in titles)
    assert added[titles[0]].fecha_fin_real == tasks[titles[0]].fecha_fin_real
    assert seed_demo_projects(NOW).tasks == 0


@pytest.mark.parametrize("change", ["completado", "atrasado"])
def test_a_project_somebody_finished_or_delayed_does_not_get_them(loaded, change):
    for title, task in test_seed_demo_projects.by_title().items():
        if any(title == item.title for item in NETWORK_HISTORY):
            task.titulo = f"Otra {title}"

    project = test_seed_demo_projects.project(NETWORK)

    if change == "completado":
        project.estado, project.fecha_fin_real = "COMPLETADO", NOW.date()
    else:
        project.fecha_inicio = NOW.date()

    db.session.commit()

    assert seed_demo_projects(NOW).tasks == 0
