"""Los sprints y el orden del backlog, sin pantallas (docs/06, RN-210 a RN-213)."""

import threading
from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy.exc import IntegrityError

from src.ticketnode.extensions import db
from src.ticketnode.formatting import local_day
from src.ticketnode.models import (
    ProjectEvent,
    ProjectHistory,
    Sprint,
    SprintState,
    Tarea,
    TareaSprint,
    TaskCategory,
)
from src.ticketnode.projects import sprints
from src.ticketnode.projects.base import ProjectDataError, ProjectRuleError
from src.ticketnode.projects.history import describe
from src.ticketnode.projects.service import ACTIONS, change_state, update_project
from src.ticketnode.sla.periods import current_time
from src.ticketnode.tasks import backlog, service
from src.ticketnode.tasks.bulk import change_tasks
from src.ticketnode.tasks.changes import change_field, undo_change
from tests import group_helpers, project_helpers
from tests.project_helpers import new_project, raw, who
from tests.task_helpers import milestone_type, move, new_task, update
from tests.ticket_helpers import run_in_threads

people = group_helpers.people
team = project_helpers.team


@pytest.fixture()
def scrum(app, team):
    with app.app_context():
        yield new_project(team, "tec", members=("tec2",), metodologia="SCRUM")


def day(offset=0) -> str:
    return str(local_day(current_time()) + timedelta(days=offset))


def new_sprint(team, project, name="Sprint 1", **changes) -> Sprint:
    sprint = sprints.create_sprint(
        project,
        {"nombre": name, "fecha_inicio": day(), "fecha_fin": day(11), **changes},
        actor=who(team, "tec"),
    )
    db.session.commit()

    return sprint


def plan(team, task, sprint) -> bool:
    changed = service.set_sprint(
        task, None if sprint is None else sprint.id, actor=who(team, "tec")
    )
    db.session.commit()

    return changed


def start(team, sprint) -> None:
    sprints.start_sprint(sprint, actor=who(team, "tec"))
    db.session.commit()


def close(team, sprint, target=0) -> int:
    moved = sprints.close_sprint(
        sprint, target if target == 0 else target.id, actor=who(team, "tec")
    )
    db.session.commit()

    return moved


def ordered(project) -> list[str]:
    return list(
        db.session.scalars(
            db.select(Tarea.titulo)
            .where(Tarea.proyecto_id == project.id)
            .order_by(Tarea.orden_backlog)
        )
    )


def last_event(event) -> ProjectHistory:
    return db.session.scalar(
        db.select(ProjectHistory)
        .where(ProjectHistory.tipo_evento == event)
        .order_by(ProjectHistory.id.desc())
    )


# --- Crear y editar --------------------------------------------------------------------------


def test_the_numbers_go_on_even_after_discarding_one(team, scrum):
    first = new_sprint(team, scrum)
    sprints.discard_sprint(first, actor=who(team, "tec"))
    second = new_sprint(team, scrum, "Otro")

    assert (first.numero, second.numero) == (1, 2)
    assert [sprint.nombre for sprint in sprints.list_sprints(scrum)] == ["Otro"]


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"nombre": " "}, "nombre"),
        ({"nombre": "x" * 61}, "nombre"),
        ({"objetivo": "x" * 501}, "objetivo"),
        ({"fecha_fin": ""}, "fecha_fin"),
        ({"fecha_inicio": ""}, "fecha_inicio"),
        ({"fecha_fin": "2027-02-28"}, "fecha_fin"),
        ({"fecha_fin": "2027-04-30"}, "fecha_fin"),
        ({"fecha_inicio": "ayer"}, "fecha_inicio"),
        ({"capacidad": "0"}, "capacidad"),
        ({"capacidad": "muchos"}, "capacidad"),
    ],
)
def test_wrong_data_is_told_next_to_its_field(team, scrum, changes, field):
    with pytest.raises(ProjectDataError) as error:
        new_sprint(
            team, scrum, **{"fecha_inicio": "2027-03-01", "fecha_fin": "2027-03-12", **changes}
        )

    assert set(error.value.problems) == {field}


def test_a_sprint_can_wait_for_its_dates_but_not_start_without_them(team, scrum):
    sprint = new_sprint(team, scrum, fecha_inicio="", fecha_fin="")
    plan(team, new_task(team, scrum), sprint)

    with pytest.raises(ProjectRuleError, match="no tiene fechas"):
        start(team, sprint)


def test_the_next_one_follows_the_last_with_its_length_and_capacity(team, scrum):
    first = sprints.suggested_data(scrum)
    assert first["nombre"] == "Sprint 1" and first["capacidad"] == ""

    last = new_sprint(
        team, scrum, fecha_inicio="2027-03-01", fecha_fin="2027-03-12", capacidad="20,5"
    )
    assert sprints.suggested_data(scrum) == {
        "nombre": "Sprint 2",
        "fecha_inicio": "2027-03-15",
        "fecha_fin": "2027-03-26",
        "capacidad": "20,5",
    }
    assert last.capacidad == Decimal("20.5")


def test_only_ten_can_be_planned(team, scrum):
    for number in range(sprints.MAX_PLANNED):
        new_sprint(team, scrum, f"Sprint {number + 1}")

    with pytest.raises(ProjectRuleError, match="Ya hay 10"):
        new_sprint(team, scrum)


def test_editing_tells_what_changed_and_checks_the_version(team, scrum):
    sprint = new_sprint(team, scrum)
    data = {"nombre": "Entradas", "fecha_inicio": day(), "fecha_fin": day(11), "capacidad": "8"}

    assert sprints.update_sprint(sprint, data, actor=who(team, "tec"), expected_version=1)
    assert describe(last_event(ProjectEvent.SPRINT_MODIFICADO)) == [
        "Sprint: Sprint 1 → Entradas",
        "Capacidad: sin definir → 8",
    ]
    assert not sprints.update_sprint(sprint, data, actor=who(team, "tec"), expected_version=2)

    with pytest.raises(ProjectRuleError, match="Otra persona"):
        sprints.update_sprint(sprint, data, actor=who(team, "tec"), expected_version=1)


def test_only_scrum_projects_have_them(app, team):
    with app.app_context():
        project = new_project(team, "tec")

        with pytest.raises(ProjectRuleError, match="Scrum"):
            new_sprint(team, project)


# --- Las tareas y su sprint ------------------------------------------------------------------


def test_a_task_goes_in_and_out_and_nothing_is_lost(team, scrum):
    task = new_task(team, scrum)
    one, two = new_sprint(team, scrum), new_sprint(team, scrum, "Sprint 2")

    assert plan(team, task, one)
    assert not plan(team, task, one)
    assert plan(team, task, two)
    assert task.sprint == two
    assert describe(last_event(ProjectEvent.TAREA_SPRINT_CAMBIADO)) == [
        "Sprint: Sprint 1 → Sprint 2"
    ]
    assert plan(team, task, None)
    assert task.sprint is None

    rows = db.session.scalars(db.select(TareaSprint).order_by(TareaSprint.id)).all()
    assert [(row.sprint_id, row.fecha_fin is None, row.pendiente) for row in rows] == [
        (one.id, False, False),
        (two.id, False, False),
    ]


def test_what_cannot_be_planned(team, scrum):
    sprint = new_sprint(team, scrum)
    phase = new_task(team, scrum, "Fase")
    new_task(team, scrum, "Paso", parent=phase)
    done = new_task(team, scrum, "Hecha")
    move(team, done)

    with pytest.raises(ProjectRuleError, match="subtareas"):
        plan(team, phase, sprint)

    with pytest.raises(ProjectRuleError, match="ya está terminada"):
        plan(team, done, sprint)

    sprints.discard_sprint(sprint, actor=who(team, "tec"))

    with pytest.raises(ProjectRuleError, match="ya no admite tareas"):
        plan(team, new_task(team, scrum), sprint)


def test_a_sprint_of_another_project_is_not_an_option(team, scrum):
    other = new_sprint(team, new_project(team, "tec", nombre="Otro", metodologia="SCRUM"))

    with pytest.raises(ProjectRuleError, match="ya no admite tareas"):
        plan(team, new_task(team, scrum), other)


def test_dividing_a_task_leaves_its_part_in_the_sprint(team, scrum):
    task, sprint = new_task(team, scrum, "Grande"), new_sprint(team, scrum)
    plan(team, task, sprint)
    part = new_task(team, scrum, "Parte", parent=task)
    db.session.refresh(task)

    assert task.sprint is None
    assert part.sprint == sprint
    # La segunda ya no: la que la contiene no está en ninguno.
    assert new_task(team, scrum, "Otra parte", parent=task).sprint is None


def test_undoing_puts_the_task_back_where_it_was(team, scrum):
    first, second = new_task(team, scrum, "Uno"), new_task(team, scrum, "Dos")
    sprint = new_sprint(team, scrum)
    place = second.orden_backlog
    change = backlog.move_task(
        second, sprint_id=sprint.id, before=first.public_id, actor=who(team, "tec")
    )
    assert second.sprint == sprint and second.orden_backlog < first.orden_backlog

    undo_change(second, change.undo, actor=who(team, "tec"))
    assert second.sprint is None and second.orden_backlog == place


def test_several_at_once_and_the_ones_that_cannot(team, scrum):
    sprint = new_sprint(team, scrum)
    one, done = new_task(team, scrum, "Uno"), new_task(team, scrum, "Hecha")
    move(team, done)
    result = change_tasks(
        scrum,
        {one.public_id: None, done.public_id: None},
        "sprint",
        sprint.id,
        actor=who(team, "tec"),
    )

    assert result.changed == [one] and one.sprint == sprint
    assert list(result.skipped.values()) == [[done.codigo]]


# --- Iniciar y cerrar ------------------------------------------------------------------------


@pytest.fixture()
def running(team, scrum):
    """Un sprint activo con una tarea hecha (3), una cancelada, una pendiente (5) y un hito."""
    sprint = new_sprint(team, scrum, capacidad="6")
    done = new_task(team, scrum, "Hecha", estimacion="3")
    gone = new_task(team, scrum, "Cancelada", estimacion="8")
    left = new_task(team, scrum, "Pendiente", estimacion="5")
    mark = new_task(team, scrum, "Entrega", tipo_id=milestone_type(), fecha_fin=day(9))

    for task in (done, gone, left, mark):
        plan(team, task, sprint)

    move(team, gone, TaskCategory.CANCELADA)
    start(team, sprint)
    move(team, done)

    return sprint, done, gone, left, mark


def test_starting_saves_what_was_committed(team, running):
    sprint = running[0]

    assert sprint.estado == SprintState.ACTIVO
    assert sprint.comprometido == 8 and sprint.completado is None
    assert describe(last_event(ProjectEvent.SPRINT_INICIADO))[-1] == (
        "Comprometido: 3 tareas, 8 puntos"
    )

    load = sprints.sprint_load(sprint)
    assert (load.tasks, load.done, load.amount, load.done_amount) == (3, 1, 8, 3)
    # Un hito no se estima, así que no falta estimarlo.
    assert load.unestimated == 0
    assert load.excess(sprint) == 2


def test_only_one_is_active_and_the_database_agrees(team, scrum, running):
    other = new_sprint(team, scrum, "Sprint 2")
    plan(team, new_task(team, scrum), other)

    with pytest.raises(ProjectRuleError, match="Primero hay que cerrar Sprint 1"):
        start(team, other)

    with pytest.raises(IntegrityError, match="uq_sprints_activo"), db.session.begin_nested():
        db.session.execute(
            db.update(Sprint)
            .where(Sprint.id == other.id)
            .values(
                estado="ACTIVO",
                fecha_iniciado=db.func.now(),
                iniciado_por_usuario_id=other.usuario_creacion_id,
                comprometido=0,
            )
        )


def test_an_empty_or_late_sprint_does_not_start(team, scrum):
    empty = new_sprint(team, scrum)

    with pytest.raises(ProjectRuleError, match="no tiene tareas por hacer"):
        start(team, empty)

    late = new_sprint(team, scrum, "Tarde", fecha_inicio=day(-9), fecha_fin=day(-1))
    plan(team, new_task(team, scrum), late)

    with pytest.raises(ProjectRuleError, match="ya pasó"):
        start(team, late)


def test_closing_carries_what_is_pending_and_keeps_what_was_done(team, scrum, running):
    sprint, done, gone, left, mark = running
    following = new_sprint(team, scrum, "Sprint 2")

    assert close(team, sprint, following) == 2
    assert (sprint.estado, sprint.completado) == (SprintState.CERRADO, 3)
    assert [t.sprint for t in (done, gone, left, mark)] == [sprint, sprint, following, following]
    assert backlog.sprint_tasks(sprint) == ([done, gone], [left, mark])
    assert describe(last_event(ProjectEvent.SPRINT_CERRADO)) == [
        "Sprint: Sprint 1",
        "Terminado: 1 tarea, 3 puntos",
        f"Sin terminar: {left.codigo}, {mark.codigo}",
        "Pasaron a: Sprint 2",
    ]

    # Lo que se comprometió y se terminó no cambia aunque cambie una estimación.
    update(team, done, estimacion="13")
    db.session.refresh(sprint)
    assert sprint.completado == 3


def test_a_sprint_closed_meanwhile_does_not_take_more_tasks(app, team, scrum, running):
    sprint, late = running[0], new_task(team, scrum, "Tarde")
    sprint_id = sprint.id
    # La página ya leyó a qué sprints puede ir.
    assert sprints.open_sprints(scrum) == [sprint]

    def meanwhile():
        actor = who(team, "admin")
        sprints.close_sprint(db.session.get(Sprint, sprint_id), 0, actor=actor)

    assert run_in_threads(app, [meanwhile], (ProjectRuleError,)) == ["ok"]

    with pytest.raises(ProjectRuleError, match="ya no admite tareas"):
        service.set_sprint(late, sprint_id, actor=who(team, "tec"))


def test_closing_asks_where_the_pending_ones_go(team, scrum, running):
    sprint = running[0]

    for wrong in (None, sprint.id, 987654):
        with pytest.raises(ProjectRuleError, match="Elige a dónde"):
            sprints.close_sprint(sprint, wrong, actor=who(team, "tec"))

    assert close(team, sprint) == 2
    assert running[3].sprint is None


def test_reopening_after_the_close_goes_to_the_backlog_and_undoing_brings_it_back(
    team, scrum, running
):
    sprint, done, *_rest = running
    close(team, sprint)
    actor = who(team, "tec")
    doing = next(s.id for s in scrum.estados_tarea if s.categoria == TaskCategory.EN_CURSO)
    change = change_field(done, "status", {"valor": doing}, actor=actor, version=None)
    db.session.commit()

    assert done.sprint is None
    # Pero se hizo en él: no cuenta como pendiente del cierre.
    assert done in backlog.sprint_tasks(sprint)[0]

    undo_change(done, change.undo, actor=actor)
    db.session.commit()
    assert done.sprint == sprint and done.terminada


def test_discarding_returns_its_tasks_and_a_running_one_cannot(team, scrum, running):
    planned = new_sprint(team, scrum, "Sprint 2")
    task = new_task(team, scrum)
    plan(team, task, planned)

    assert sprints.discard_sprint(planned, actor=who(team, "tec")) == 1
    assert task.sprint is None

    with pytest.raises(ProjectRuleError, match="ya empezó"):
        sprints.discard_sprint(running[0], actor=who(team, "tec"))


def test_a_running_sprint_is_closed_before_finishing_or_changing_the_project(
    team, scrum, running
):
    actor = who(team, "tec")

    with pytest.raises(ProjectDataError) as error:
        update_project(
            scrum, raw(metodologia="KANBAN"), actor=actor, expected_version=scrum.version
        )

    assert "metodologia" in error.value.problems
    change_state(scrum, ACTIONS["start"], actor=actor)

    with pytest.raises(ProjectRuleError, match="Primero hay que cerrar Sprint 1"):
        change_state(scrum, ACTIONS["complete"], actor=actor)


def test_two_people_starting_at_once_leave_one_active(app, team, scrum):
    ids = []

    for number in (1, 2):
        sprint = new_sprint(team, scrum, f"Sprint {number}")
        plan(team, new_task(team, scrum), sprint)
        ids.append(sprint.id)

    ready = threading.Barrier(2)
    started = []

    def begin(sprint_id):
        with app.app_context():
            sprint, actor = db.session.get(Sprint, sprint_id), who(team, "tec")
            ready.wait(timeout=10)

            try:
                sprints.start_sprint(sprint, actor=actor)
                db.session.commit()
                started.append(sprint_id)
            except ProjectRuleError:
                db.session.rollback()

    threads = [threading.Thread(target=begin, args=(sprint_id,)) for sprint_id in ids]

    for thread in threads:
        thread.start()

    for thread in threads:
        thread.join(timeout=30)

    db.session.expire_all()
    assert len(started) == 1
    assert sprints.active_sprint(scrum).id == started[0]


# --- El orden --------------------------------------------------------------------------------


def place(team, task, **where) -> None:
    backlog.move_task(
        task,
        sprint_id=None if task.sprint is None else task.sprint.id,
        actor=who(team, "tec"),
        **where,
    )
    db.session.commit()


def test_a_task_goes_before_or_after_another(team, scrum):
    a, b, c = (new_task(team, scrum, title) for title in "ABC")
    version = c.version

    place(team, c, before=a.public_id)
    assert ordered(scrum) == ["C", "A", "B"]
    place(team, c, after=a.public_id)
    assert ordered(scrum) == ["A", "C", "B"]
    place(team, a, after=b.public_id)
    assert ordered(scrum) == ["C", "B", "A"]
    place(team, a, before=a.public_id)
    assert ordered(scrum) == ["C", "B", "A"]
    # Ordenar no cambia la tarea: quien la edita no pierde lo que escribe.
    assert c.version == version
    assert new_task(team, scrum, "D") and ordered(scrum)[-1] == "D"


def test_moving_many_times_to_the_same_place_never_runs_out_of_room(team, scrum):
    tasks = [new_task(team, scrum, title) for title in "ABCD"]
    expected = ["A", "B", "C", "D"]

    # Cada vuelta deja la mitad del hueco: con 1024 se agota a la undécima.
    for turn in range(30):
        moving = tasks[1 + turn % 3]
        place(team, moving, after=tasks[0].public_id)
        expected.remove(moving.titulo)
        expected.insert(1, moving.titulo)
        assert ordered(scrum) == expected


def test_a_neighbour_that_is_not_there_any_more(team, scrum):
    task = new_task(team, scrum)
    foreign = new_task(team, new_project(team, "tec", nombre="Otro", metodologia="SCRUM"))

    for number in (foreign.public_id, 987654):
        with pytest.raises(ProjectRuleError, match="El backlog cambió"):
            place(team, task, before=number)
