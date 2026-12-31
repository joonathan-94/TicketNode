"""Las tareas que se repiten (EVO-57; docs/06, RN-255 a RN-257)."""

from datetime import UTC, date, datetime, timedelta

import pytest

from src.ticketnode.extensions import db
from src.ticketnode.formatting import local_day
from src.ticketnode.models import Tarea, TareaRecurrente, TipoTarea
from src.ticketnode.projects.base import ProjectDataError, ProjectRuleError
from src.ticketnode.projects.history import describe, shown_event
from src.ticketnode.projects.labels import archive_label
from src.ticketnode.projects.members import remove_member
from src.ticketnode.projects.service import ACTIONS, change_state, delete_project
from src.ticketnode.scheduler import run_once, run_recurring_tasks
from src.ticketnode.sla.periods import current_time
from src.ticketnode.tasks.cadence import cadence_text, next_date
from src.ticketnode.tasks.recurring import (
    FIELDS,
    created_so_far,
    get_recurring,
    pause_recurring,
    remove_recurring,
    update_recurring,
)
from tests import group_helpers, project_helpers
from tests.automation_helpers import new_recurring, new_rule, runs, weekly
from tests.project_helpers import member_of, new_project, who
from tests.task_helpers import (
    assignees,
    event_names,
    events,
    load_project,
    move,
    new_label,
    notice_types,
)
from tests.ticket_helpers import run_in_threads

people = group_helpers.people
team = project_helpers.team


@pytest.fixture()
def ctx(app, team):
    with app.app_context():
        yield team


@pytest.fixture()
def private(app, team):
    """El proyecto privado de Diego (`tec`), con Valentina (`tec2`) como Miembro."""
    with app.app_context():
        return new_project(team, "tec", members=("tec2",)).public_id


def today() -> date:
    return local_day(current_time())


def monday() -> date:
    """El lunes de la semana que viene: siempre está por llegar."""
    day = today()

    return day + timedelta(days=7 - day.weekday())


def schedule(day) -> int:
    count, failures = run_recurring_tasks(datetime(day.year, day.month, day.day, 15, tzinfo=UTC))
    assert failures == 0

    return count


def created() -> list[Tarea]:
    return list(db.session.scalars(db.select(Tarea).order_by(Tarea.id)))


def saved(item) -> dict:
    """Los datos como los enviaría su formulario."""
    data = {field: getattr(item, field) for field in FIELDS}

    return {
        name: value if isinstance(value, list) else "" if value is None else str(value)
        for name, value in data.items()
    }


def change(team, item, by="tec", version=None, **changes) -> bool:
    changed = update_recurring(
        item,
        saved(item) | changes,
        actor=who(team, by),
        assignee_ids=[user.id for user in item.responsables],
        label_ids=[label.id for label in item.etiquetas],
        expected_version=version or item.version,
    )
    db.session.commit()

    return changed


# --- Cada cuánto ------------------------------------------------------------------------------


def dates(count=4, after="2026-11-01", **data) -> list[str]:
    item = TareaRecurrente(
        **{
            "cada": 1,
            "dias_semana": None,
            "dia_mes": None,
            "fecha_inicio": date(2026, 11, 2),
            "fecha_fin": None,
            **data,
        }
    )
    day, found = date.fromisoformat(after), []

    while len(found) < count and (day := next_date(item, day)) is not None:
        found.append(day.isoformat())

    return found


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        (
            {"frecuencia": "SEMANAL", "dias_semana": [1, 4]},
            ["2026-11-02", "2026-11-05", "2026-11-09", "2026-11-12"],
        ),
        (
            {"frecuencia": "SEMANAL", "cada": 2, "dias_semana": [1]},
            ["2026-11-02", "2026-11-16", "2026-11-30", "2026-12-14"],
        ),
        (
            {"frecuencia": "MENSUAL", "dia_mes": 31},
            ["2026-11-30", "2026-12-31", "2027-01-31", "2027-02-28"],
        ),
        (
            {"frecuencia": "MENSUAL", "cada": 12, "dia_mes": 29, "after": "2027-01-01"},
            ["2027-11-29", "2028-11-29", "2029-11-29", "2030-11-29"],
        ),
        (
            {"frecuencia": "SEMANAL", "dias_semana": [1], "fecha_fin": date(2026, 11, 10)},
            ["2026-11-02", "2026-11-09"],
        ),
    ],
)
def test_the_next_date(data, expected):
    assert dates(**data) == expected


def test_the_same_week_counts_from_the_start_and_not_from_the_last_one():
    """Cada 2 semanas desde un miércoles: la semana del inicio es la primera."""
    assert dates(
        frecuencia="SEMANAL", cada=2, dias_semana=[1, 5], fecha_inicio=date(2026, 11, 4)
    ) == ["2026-11-06", "2026-11-16", "2026-11-20", "2026-11-30"]


# --- Programarla ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"titulo": " "}, "titulo"),
        ({"frecuencia": "ANUAL"}, "frecuencia"),
        ({"cada": "0"}, "cada"),
        ({"cada": "13"}, "cada"),
        ({"dias_semana": []}, "dias_semana"),
        ({"dias_semana": [8]}, "dias_semana"),
        ({"frecuencia": "MENSUAL", "dia_mes": ""}, "dia_mes"),
        ({"frecuencia": "MENSUAL", "dia_mes": "32"}, "dia_mes"),
        ({"plazo": "61"}, "plazo"),
        ({"plazo": "-1"}, "plazo"),
        ({"fecha_inicio": ""}, "fecha_inicio"),
        ({"fecha_inicio": "ayer"}, "fecha_inicio"),
        ({"fecha_fin": "2026-11-01"}, "fecha_fin"),
        ({"tipo_id": "999999"}, "tipo_id"),
    ],
)
def test_what_is_wrong_is_told_with_its_field(ctx, private, changes, field):
    with pytest.raises(ProjectDataError) as error:
        new_recurring(ctx, load_project(private), **changes)

    assert set(error.value.problems) == {field}


def test_only_who_participates_can_receive_it(ctx, private):
    with pytest.raises(ProjectDataError) as error:
        new_recurring(ctx, load_project(private), to=("sup",))

    assert set(error.value.problems) == {"responsables"}


def test_saving_it_untouched_changes_nothing(ctx, private):
    project = load_project(private)
    kind = db.session.scalar(db.select(TipoTarea.id).where(TipoTarea.codigo == "HITO"))
    label = new_label(ctx, project, "Respaldos")

    for changes in ({}, {"frecuencia": "MENSUAL", "dia_mes": "31"}, {"frecuencia": "DIARIA"}):
        item = new_recurring(
            ctx,
            project,
            to=("tec2",),
            labels=[label.id],
            tipo_id=str(kind),
            descripcion="Los pasos",
            **changes,
        )
        before = len(events())
        assert not change(ctx, item)
        assert len(events()) == before


def test_changing_it_moves_the_next_one_and_keeps_its_story(ctx, private):
    project = load_project(private)
    item = new_recurring(ctx, project, fecha_inicio=monday().isoformat())
    assert item.proxima_fecha == monday()

    change(ctx, item, titulo="Probar los respaldos", dias_semana=[3])
    assert item.proxima_fecha == monday() + timedelta(days=2)
    assert event_names(project)[-2:] == ["RECURRENTE_PROGRAMADA", "RECURRENTE_MODIFICADA"]
    assert "miércoles" in str(describe(events(project)[-1]))

    with pytest.raises(ProjectRuleError):
        change(ctx, item, titulo="Tarde", version=1)


# --- Crearlas ---------------------------------------------------------------------------------


def test_it_is_created_once_with_everything(ctx, private):
    project = load_project(private)
    label = new_label(ctx, project, "Respaldos")
    item = new_recurring(
        ctx,
        project,
        to=("tec", "tec2"),
        labels=[label.id],
        fecha_inicio=monday().isoformat(),
        plazo="2",
    )
    assert schedule(monday() - timedelta(days=3)) == 0
    assert schedule(monday()) == 1
    assert schedule(monday()) == 0

    (task,) = created()
    assert task.titulo == "Revisar los respaldos"
    assert assignees(task) == ["tec1", "tec2"]
    assert [each.nombre for each in task.etiquetas] == ["Respaldos"]
    assert (task.fecha_inicio, task.fecha_fin) == (monday(), monday() + timedelta(days=2))
    assert (task.recurrente_id, task.fecha_ocurrencia) == (item.id, monday())
    assert item.proxima_fecha == monday() + timedelta(days=7)
    # Nadie la creó a mano: el aviso llega también a quien la programó.
    assert notice_types(ctx, "tec") == ["TAREA_ASIGNADA"]
    assert shown_event(events(project)[-1])["author"] == "Sistema"


def test_the_next_one_is_created_even_if_the_last_is_pending(ctx, private):
    project = load_project(private)
    item = new_recurring(ctx, project, fecha_inicio=monday().isoformat())

    for week in range(3):
        assert schedule(monday() + timedelta(weeks=week)) == 1

    move(ctx, created()[0])
    assert created_so_far(project) == {item.id: (3, 2)}


def test_after_days_without_the_scheduler_there_is_only_one(ctx, private):
    item = new_recurring(ctx, load_project(private), frecuencia="DIARIA")
    late = monday() + timedelta(days=9)
    assert schedule(late) == 1
    assert [task.fecha_ocurrencia for task in created()] == [late]
    assert item.proxima_fecha == late + timedelta(days=1)


def test_what_falls_on_a_weekend_is_created_on_monday(ctx, private):
    item = new_recurring(
        ctx,
        load_project(private),
        dias_semana=[6],
        fecha_inicio=(monday() - timedelta(days=7)).isoformat(),
    )
    saturday = monday() - timedelta(days=2)
    assert item.proxima_fecha == saturday
    assert schedule(saturday) == 0
    assert schedule(monday()) == 1
    assert item.proxima_fecha == saturday + timedelta(days=7)


def test_what_is_gone_does_not_stop_it(ctx, private):
    project = load_project(private)
    label = new_label(ctx, project, "Respaldos")
    kind = db.session.scalar(db.select(TipoTarea).where(TipoTarea.codigo != "HITO").limit(1))
    new_recurring(
        ctx,
        project,
        to=("tec", "tec2"),
        labels=[label.id],
        tipo_id=str(kind.id),
        fecha_inicio=monday().isoformat(),
    )
    kind.activo = False
    archive_label(project, label, actor=who(ctx, "tec"))
    remove_member(project, member_of(project, ctx, "tec2"), actor=who(ctx, "tec"))
    db.session.commit()

    assert schedule(monday()) == 1
    (task,) = created()
    assert (assignees(task), task.tipo_id, task.etiquetas) == (["tec1"], None, [])


def test_paused_removed_or_finished_it_creates_nothing(ctx, private):
    project = load_project(private)
    actor = who(ctx, "tec")
    paused, removed, active = (
        new_recurring(ctx, project, titulo=name, fecha_inicio=monday().isoformat())
        for name in ("En pausa", "Quitada", "En marcha")
    )
    pause_recurring(paused, True, actor=actor)
    remove_recurring(removed, actor=actor)
    db.session.commit()
    assert get_recurring(project, removed.id) is None

    assert schedule(monday()) == 1
    assert [task.recurrente_id for task in created()] == [active.id]

    for slug in ("start", "complete"):
        change_state(project, ACTIONS[slug], actor=actor, reason=None)

    db.session.commit()
    assert schedule(monday() + timedelta(days=7)) == 0

    with pytest.raises(ProjectRuleError):
        pause_recurring(paused, False, actor=actor)


def test_two_schedulers_create_only_one(app, team, private):
    with app.app_context():
        new_recurring(team, load_project(private), fecha_inicio=monday().isoformat())

    assert run_in_threads(app, [lambda: schedule(monday())] * 2) == ["ok", "ok"]

    with app.app_context():
        assert len(created()) == 1


def test_it_does_not_create_what_was_paused_meanwhile(app, ctx, private, monkeypatch):
    """El planificador ya la eligió; otra persona la pausa antes de que la cree."""
    from src.ticketnode import scheduler

    item = new_recurring(ctx, load_project(private), fecha_inicio=monday().isoformat())
    real = scheduler.due_recurring

    def paused_after(day):
        found = real(day)

        def pause():
            other = get_recurring(load_project(private), item.id)
            pause_recurring(other, True, actor=who(ctx, "tec"))

        db.session.rollback()
        assert run_in_threads(app, [pause], (ProjectRuleError,)) == ["ok"]

        return found

    monkeypatch.setattr(scheduler, "due_recurring", paused_after)
    assert schedule(monday()) == 0 and created() == []


def test_the_whole_run_counts_them_and_the_rules_see_them(ctx, private):
    project = load_project(private)
    rule = new_rule(ctx, project, evento="ASIGNADA", accion_aviso="GESTION")
    new_recurring(ctx, project, to=("tec2",), fecha_inicio=monday().isoformat())
    day = monday()
    result = run_once(datetime(day.year, day.month, day.day, 15, tzinfo=UTC))

    assert (result.created, result.failures) == (1, 0)
    assert runs(rule)[0].usuario_id is None


def test_the_cadence_in_words(ctx, private):
    project = load_project(private)
    words = [
        cadence_text(new_recurring(ctx, project, **changes))
        for changes in (
            {},
            {"cada": "2", "dias_semana": [1, 4]},
            {"frecuencia": "DIARIA"},
            {"frecuencia": "MENSUAL", "dia_mes": "31"},
        )
    ]
    assert len(set(words)) == 4 and "lunes" in words[0] and "jueves" in words[1]


def test_a_project_with_them_is_not_deleted(ctx, private):
    """Son contenido, como una tarea: se cancela o se archiva."""
    project = load_project(private)
    new_recurring(ctx, project, to=("tec2",), labels=[new_label(ctx, project, "R").id])

    with pytest.raises(ProjectRuleError):
        delete_project(project, actor=who(ctx, "admin"))


def test_the_default_data_is_valid(ctx, private):
    assert new_recurring(ctx, load_project(private), **weekly()).en_marcha
