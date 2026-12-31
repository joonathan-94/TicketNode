"""El avance de un sprint día a día y la velocidad del equipo (docs/06, RN-214 y RN-215)."""

from datetime import date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import update

from src.ticketnode.extensions import db
from src.ticketnode.formatting import local_day, start_of_local_day
from src.ticketnode.models import (
    EstadoTareaProyecto,
    ProjectEvent,
    ProjectHistory,
    Proyecto,
    Sprint,
    TareaSprint,
    TaskCategory,
)
from src.ticketnode.projects.sprint_charts import (
    done_chart,
    left_chart,
    scale,
    velocity_chart,
)
from src.ticketnode.projects.sprint_metrics import (
    MAX_CHART_DAYS,
    Outlook,
    outlook,
    sprint_progress,
    velocity_of,
)
from src.ticketnode.projects.sprints import (
    close_sprint,
    create_sprint,
    list_sprints,
    start_sprint,
)
from src.ticketnode.seeds.demo_projects import _stamp
from src.ticketnode.seeds.demo_projects_data import INVENTORY, PORTAL
from src.ticketnode.tasks import service
from src.ticketnode.tasks.changes import change_field
from src.ticketnode.tasks.workdays import Workdays
from tests import group_helpers, project_helpers, test_seed_demo_projects
from tests.conftest import NOW
from tests.project_helpers import new_project, who
from tests.task_helpers import move, new_task, state_of

people = group_helpers.people
team = project_helpers.team
loaded = test_seed_demo_projects.loaded

# Un lunes sin feriados cerca.
MONDAY = date(2026, 10, 19)


def noon(day: date, hour: int = 12) -> datetime:
    return start_of_local_day(day) + timedelta(hours=hour)


@pytest.fixture()
def scrum(app, team):
    with app.app_context():
        yield new_project(team, "tec", members=("tec2",), metodologia="SCRUM")


class Teller:
    """Hace lo mismo que la aplicación, pero fechado el día que se le diga."""

    def __init__(self, team, project):
        self.team, self.project, self.actor = team, project, who(team, "tec")
        self.tasks = {}

    def sprint(self, start=MONDAY, days=11) -> Sprint:
        self.current = create_sprint(
            self.project,
            {
                "nombre": "Sprint",
                "fecha_inicio": str(start),
                "fecha_fin": str(start + timedelta(days=days)),
            },
            actor=self.actor,
        )

        return self.current

    def add(self, title, points, day=None, *, to_sprint=True):
        self.tasks[title] = task = new_task(self.team, self.project, title, estimacion=points)

        if to_sprint:
            self.put(title, day)

        return task

    def put(self, title, day=None, sprint_id=0):
        service.set_sprint(
            self.tasks[title],
            self.current.id if sprint_id == 0 else sprint_id,
            actor=self.actor,
        )
        self.happened(day or MONDAY - timedelta(days=3))

    def state(self, title, category, day, hour=12):
        task = self.tasks[title]
        service.change_state(task, state_of(self.project, category), actor=self.actor)
        self.happened(day, hour)

    def estimate(self, title, points, day):
        task = self.tasks[title]
        change_field(
            task, "estimate", {"estimacion": points}, actor=self.actor, version=task.version
        )
        self.happened(day)

    def start(self, day=MONDAY):
        start_sprint(self.current, actor=self.actor, today=day)
        self.happened(day, 9)

    def close(self, day):
        close_sprint(self.current, 0, actor=self.actor)
        self.happened(day, 17)

    def happened(self, day, hour=12):
        _stamp(noon(day, hour))
        db.session.commit()
        db.session.refresh(self.actor)

    def progress(self, today):
        db.session.expire_all()

        return sprint_progress(self.current, now=noon(today, 18), workdays=Workdays())


@pytest.fixture()
def tell(team, scrum):
    return Teller(team, scrum)


def day(offset: int) -> date:
    return MONDAY + timedelta(days=offset)


def left(progress) -> list[int]:
    return [int(item.left) for item in progress.reached]


# --- El avance -------------------------------------------------------------------------------


def test_each_day_tells_what_was_left(tell):
    tell.sprint()
    tell.add("Uno", "3")
    tell.add("Dos", "5")
    tell.start()
    tell.state("Uno", TaskCategory.HECHA, day(1))
    progress = tell.progress(day(3))

    assert left(progress) == [8, 8, 5, 5, 5]
    assert [int(item.total) for item in progress.reached] == [8] * 5
    # Los días que faltan se dibujan, pero todavía no dicen nada.
    assert (len(progress.days), progress.days[-1].day, progress.days[-1].left) == (13, day(11), None)
    assert progress.in_points and not progress.changes and not progress.cut


def test_a_reopened_task_goes_back_up(tell):
    tell.sprint()
    tell.add("Uno", "3")
    tell.start()
    tell.state("Uno", TaskCategory.HECHA, day(1))
    tell.state("Uno", TaskCategory.EN_CURSO, day(2))
    tell.state("Uno", TaskCategory.HECHA, day(3))

    assert left(tell.progress(day(3))) == [3, 3, 0, 3, 0]


def test_work_that_comes_goes_or_changes_size_is_told(tell):
    tell.sprint()

    for title in ("Uno", "Dos", "Tres"):
        tell.add(title, "3")

    tell.start()
    tell.add("Urgente", "2", day(1))
    tell.put("Dos", day(2), sprint_id=None)
    tell.estimate("Uno", "8", day(3))
    tell.state("Tres", TaskCategory.CANCELADA, day(4))
    tell.state("Tres", TaskCategory.POR_HACER, day(7))
    progress = tell.progress(day(7))

    assert left(progress) == [9, 9, 11, 8, 13, 10, 10, 10, 13]
    assert [(c.day, c.title, c.text, int(c.difference)) for c in progress.changes] == [
        (day(1), "Urgente", "Entró", 2),
        (day(2), "Dos", "Salió", -3),
        (day(3), "Uno", "Cambió su estimación", 5),
        (day(4), "Tres", "Se canceló", -3),
        (day(7), "Tres", "Se retomó", 3),
    ]


def test_what_comes_and_goes_the_same_day_is_not_a_change(tell):
    tell.sprint()
    tell.add("Uno", "3")
    tell.start()
    tell.add("Otra", "5", to_sprint=False)
    tell.put("Otra", day(1))
    tell.put("Otra", day(1), sprint_id=None)

    assert tell.progress(day(2)).changes == []


def test_a_closed_sprint_ends_with_what_was_pending(tell):
    tell.sprint()
    tell.add("Uno", "3")
    tell.add("Dos", "5")
    tell.start()
    tell.state("Uno", TaskCategory.HECHA, day(1))
    tell.close(day(2))
    # Lo que pasa después ya no es de este sprint.
    tell.state("Dos", TaskCategory.HECHA, day(4))
    tell.estimate("Dos", "1", day(5))
    tell.state("Uno", TaskCategory.EN_CURSO, day(6))
    progress = tell.progress(day(8))

    assert left(progress) == [8, 8, 5, 5]
    assert progress.last.done == tell.current.completado == 3


def test_the_even_pace_only_goes_down_on_workdays(tell):
    tell.sprint()
    tell.add("Uno", "10")
    tell.start()
    progress = tell.progress(day(0))
    ideal = [int(item.ideal) for item in progress.days]

    # De lunes a viernes de la semana siguiente: diez días laborales, un punto cada uno.
    assert ideal == [10, 9, 8, 7, 6, 5, 5, 5, 4, 3, 2, 1, 0]
    assert [item.works for item in progress.days[6:8]] == [False, False]


def test_being_late_is_measured_against_the_day_before(tell):
    tell.sprint()
    tell.add("Uno", "10")
    tell.start()

    # Al terminar el primer día tocaría haber hecho uno, pero ese día todavía no termina.
    assert tell.progress(day(0)).behind is None
    assert tell.progress(day(1)).behind == 1
    tell.state("Uno", TaskCategory.HECHA, day(1))
    assert tell.progress(day(1)).behind is None


def test_without_estimates_it_counts_tasks(tell):
    tell.sprint()
    tell.add("Uno", None)
    tell.add("Dos", None)
    tell.start()
    tell.state("Uno", TaskCategory.HECHA, day(1))
    progress = tell.progress(day(1))

    assert not progress.in_points
    assert left(progress) == [2, 2, 1]


def test_a_sprint_nobody_closes_does_not_grow_forever(tell):
    tell.sprint()
    tell.add("Uno", "3")
    tell.start()
    progress = tell.progress(day(400))

    assert progress.cut
    assert len(progress.days) == MAX_CHART_DAYS + 1
    assert all(item.ideal == 0 for item in progress.days[13:])


def test_there_is_nothing_to_tell_before_it_starts(tell):
    tell.sprint()
    tell.add("Uno", "3")

    assert tell.progress(day(0)) is None


def test_renaming_a_state_does_not_change_the_past(tell, scrum):
    tell.sprint()
    tell.add("Uno", "3")
    tell.start()
    tell.state("Uno", TaskCategory.HECHA, day(1))
    tell.state("Uno", TaskCategory.EN_CURSO, day(3))
    db.session.get(EstadoTareaProyecto, state_of(scrum, TaskCategory.HECHA)).nombre = "Lista"
    db.session.commit()

    assert left(tell.progress(day(3))) == [3, 3, 0, 0, 3]


def test_a_change_saved_without_its_category_is_read_by_its_name(tell):
    """Los anteriores a `v2.2.0`."""
    tell.sprint()
    tell.add("Uno", "3")
    tell.start()
    tell.state("Uno", TaskCategory.HECHA, day(1))
    tell.state("Uno", TaskCategory.EN_CURSO, day(3))
    db.session.execute(
        update(ProjectHistory).values(contexto=None).execution_options(synchronize_session=False)
    )
    db.session.commit()

    assert left(tell.progress(day(3))) == [3, 3, 0, 0, 3]


def test_every_change_of_state_keeps_its_category(team, scrum):
    task = new_task(team, scrum, "Uno")
    move(team, task, TaskCategory.HECHA)
    events = db.session.scalars(
        db.select(ProjectHistory)
        .where(
            ProjectHistory.tipo_evento.in_(
                (ProjectEvent.TAREA_CREADA, ProjectEvent.TAREA_ESTADO_CAMBIADO)
            )
        )
        .order_by(ProjectHistory.id)
    ).all()

    assert [event.contexto["categoria"] for event in events] == ["POR_HACER", "HECHA"]


# --- Coincide con lo que se guardó -----------------------------------------------------------


def test_the_story_of_each_demo_sprint_matches_its_saved_numbers(loaded):
    started = db.session.scalars(
        db.select(Sprint).where(Sprint.fecha_iniciado.is_not(None))
    ).all()
    workdays = Workdays()

    assert len(started) == 8

    for sprint in started:
        progress = sprint_progress(sprint, now=NOW, workdays=workdays)
        assert progress.days[0].total == sprint.comprometido
        assert sum(c.difference for c in progress.changes) == progress.last.total - sprint.comprometido

        if sprint.completado is not None:
            assert progress.last.done == sprint.completado, sprint.nombre


# --- La velocidad ----------------------------------------------------------------------------


def closed(*numbers) -> list:
    """Sprints cerrados, del último al primero, como (comprometido, terminado)."""
    return [
        SimpleNamespace(
            nombre=f"S{n}", comprometido=Decimal(a), completado=Decimal(b), fecha_fin=MONDAY
        )
        for n, (a, b) in enumerate(numbers)
    ]


def test_the_velocity_is_the_average_of_the_last_three():
    velocity = velocity_of(closed((16, 19), (15, 7), (16, 18), (99, 99)))

    assert [s.nombre for s in velocity.sprints] == ["S3", "S2", "S1", "S0"]
    assert (velocity.average, velocity.fulfilled) == (Decimal("14.7"), 94)
    assert len(velocity_of(closed(*[(1, 1)] * 20)).sprints) == 8


@pytest.mark.parametrize("numbers", [(), ((5, 0),), ((0, 0),)])
def test_without_points_there_is_no_velocity(numbers):
    velocity = velocity_of(closed(*numbers))

    assert velocity.average is None
    assert Outlook(Decimal(10), 0).sprints_left(velocity) is None


def test_how_many_sprints_are_left_rounds_up():
    velocity = velocity_of(closed((10, 10)))

    assert Outlook(Decimal(21), 0).sprints_left(velocity) == 3
    assert Outlook(Decimal(0), 0).sprints_left(velocity) is None


def test_the_outlook_counts_every_pending_task_once(loaded):
    project = db.session.scalar(db.select(Proyecto).where(Proyecto.nombre == PORTAL.name))
    pending = outlook(project)

    # Lo que falta del sprint activo, lo planificado y lo que espera; la encuesta no tiene puntos.
    assert (pending.amount, pending.unestimated) == (10 + 13 + 8, 1)

    inventory = db.session.scalar(db.select(Proyecto).where(Proyecto.nombre == INVENTORY.name))
    # Una épica no suma: suman sus partes. Un hito no se estima.
    assert outlook(inventory).unestimated == 0


# --- El dibujo -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("largest", "labels"),
    [
        ("0", ["0", "1"]),
        ("3", ["0", "1", "2", "3"]),
        ("16", ["0", "5", "10", "15", "20"]),
        ("0.5", ["0", "1"]),
        ("4001", ["0", "2.000", "4.000", "6.000"]),
    ],
)
def test_the_axis_uses_few_round_numbers(largest, labels):
    y_of, ticks = scale([Decimal(largest)])

    assert [text for _y, text in ticks] == labels
    assert ticks[0][0] == 200 and ticks[-1][0] == 18
    assert 18 <= y_of(Decimal(largest)) <= 200


def test_the_drawings_stay_inside_and_agree_with_the_numbers(loaded):
    project = db.session.scalar(db.select(Proyecto).where(Proyecto.nombre == PORTAL.name))
    sprints = list_sprints(project)
    progress = sprint_progress(sprints[0], now=NOW, workdays=Workdays())
    charts = [left_chart(progress), done_chart(progress)]

    for chart in charts:
        assert len(chart.points) == len(progress.reached)
        assert all(0 <= point["x"] <= 100 for point in chart.points)
        assert all(18 <= row["y"] <= 200 for point in chart.points for row in point["rows"])
        assert len(chart.x_labels) <= 6

    assert [line.value for line in charts[1].lines] == ["8", "18"]
    # Dos fines de semana, cada uno una sola franja.
    assert len(charts[0].rests) == 2

    velocity = velocity_chart(velocity_of(s for s in sprints if not s.abierto))
    assert [column.label for column in velocity.columns] == ["8", "13", "18", "7", "19"]
    assert max(column.done[1] for column in velocity.columns) < 200


def test_no_row_of_the_demo_is_left_without_its_sprint(loaded):
    """Cada fila cerrada como pendiente tiene otra que sigue en el sprint siguiente."""
    pending = db.session.scalars(db.select(TareaSprint).where(TareaSprint.pendiente)).all()
    names = dict(db.session.execute(db.select(EstadoTareaProyecto.id, EstadoTareaProyecto.nombre)).all())

    assert names and len(pending) == 4

    for link in pending:
        after = db.session.scalar(
            db.select(TareaSprint).where(
                TareaSprint.tarea_id == link.tarea_id, TareaSprint.fecha_inicio >= link.fecha_fin
            )
        )
        assert local_day(after.fecha_inicio) == local_day(link.fecha_fin)
