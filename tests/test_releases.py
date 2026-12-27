"""Las versiones de un proyecto y sus notas, sin pantallas (docs/06, RN-216 a RN-218)."""

import pytest
from sqlalchemy.exc import IntegrityError

from src.workdesk.extensions import db
from src.workdesk.models import (
    ReleaseState,
    Tarea,
    TareaTicket,
    TaskCategory,
    TipoTarea,
)
from src.workdesk.projects import releases
from src.workdesk.projects.base import ProjectDataError, ProjectRuleError
from src.workdesk.projects.history import describe
from src.workdesk.projects.service import set_archived, update_project
from src.workdesk.tasks import service
from src.workdesk.tasks.bulk import change_tasks
from src.workdesk.tasks.changes import change_field, undo_change
from src.workdesk.tasks.links import link_ticket
from src.workdesk.tasks.triage import released_fix
from src.workdesk.tickets.assignment import assign_technician
from tests import group_helpers, project_helpers
from tests.project_helpers import new_project, raw, who
from tests.task_helpers import (
    event_names,
    events,
    move,
    new_task,
    notice_types,
    notices,
    state_of,
)
from tests.ticket_helpers import make_ticket, run_in_threads, ticket_by_public_id

people = group_helpers.people
team = project_helpers.team


@pytest.fixture()
def scrum(app, team):
    with app.app_context():
        yield new_project(team, "tec", members=("tec2",), metodologia="SCRUM")


def new_release(team, project, name="1.0", **changes):
    release = releases.create_release(project, {"nombre": name, **changes}, actor=who(team, "tec"))
    db.session.commit()

    return release


def ship(team, task, release) -> bool:
    changed = service.set_release(
        task, None if release is None else release.id, actor=who(team, "tec")
    )
    db.session.commit()

    return changed


def publish(team, release, target=0) -> int:
    moved = releases.publish_release(release, target, actor=who(team, "tec"))
    db.session.commit()

    return moved


def kind(code) -> str:
    return str(db.session.scalar(db.select(TipoTarea.id).where(TipoTarea.codigo == code)))


def done_task(team, project, title, release=None, **changes):
    task = new_task(team, project, title, **changes)
    move(team, task)

    if release is not None:
        ship(team, task, release)

    return task


# --- Crear y editar --------------------------------------------------------------------------


def test_a_release_is_created_numbered_and_told(team, scrum):
    first = new_release(team, scrum, "1.0", fecha_prevista="2026-12-31", descripcion="  Lo  primero ")
    second = new_release(team, scrum, "1.1")

    assert (first.numero, second.numero) == (1, 2)
    assert (first.descripcion, first.planificada, first.notas) == ("Lo primero", True, None)
    assert event_names(scrum)[-2:] == ["VERSION_CREADA"] * 2


@pytest.mark.parametrize(
    ("values", "field"),
    [
        ({"nombre": "  "}, "nombre"),
        ({"nombre": "x" * 41}, "nombre"),
        ({"nombre": "2.0", "descripcion": "x" * 501}, "descripcion"),
        ({"nombre": "2.0", "fecha_prevista": "31-31-2026"}, "fecha_prevista"),
        ({"nombre": "1.0"}, "nombre"),
        ({"nombre": "RC"}, "nombre"),
    ],
)
def test_wrong_data_is_explained_in_its_field(team, scrum, values, field):
    new_release(team, scrum, "1.0")
    new_release(team, scrum, "rc")

    with pytest.raises(ProjectDataError) as problem:
        releases.create_release(scrum, values, actor=who(team, "tec"))

    assert list(problem.value.problems) == [field]


def test_the_same_name_is_free_in_another_project_and_after_discarding(app, team, scrum):
    release = new_release(team, scrum)
    new_release(team, new_project(team, "tec", metodologia="KANBAN"))
    releases.discard_release(release, actor=who(team, "tec"))
    db.session.commit()

    assert new_release(team, scrum).numero == 2


@pytest.mark.parametrize("method", ["CLASICO", "PERSONAL"])
def test_only_scrum_and_kanban_have_releases(app, team, method):
    with app.app_context():
        project = new_project(team, "tec", metodologia=method)

        with pytest.raises(ProjectRuleError, match="Scrum y Kanban"):
            releases.create_release(project, {"nombre": "1.0"}, actor=who(team, "tec"))


def test_there_is_a_limit_of_planned_releases(team, scrum, monkeypatch):
    monkeypatch.setattr(releases, "MAX_PLANNED", 1)
    new_release(team, scrum)

    with pytest.raises(ProjectRuleError, match="publica o descarta alguna"):
        releases.create_release(scrum, {"nombre": "1.1"}, actor=who(team, "tec"))


def test_editing_checks_the_version_and_tells_only_what_changed(team, scrum):
    release = new_release(team, scrum)
    actor = who(team, "tec")

    with pytest.raises(ProjectRuleError, match="Otra persona cambió"):
        releases.update_release(release, {"nombre": "2.0"}, actor=actor, expected_version=99)

    assert not releases.update_release(release, {"nombre": "1.0"}, actor=actor, expected_version=1)
    assert releases.update_release(release, {"nombre": "2.0"}, actor=actor, expected_version=1)
    db.session.commit()
    entry = events(scrum)[-1]

    assert (entry.valor_anterior, entry.valor_nuevo) == ({"version": "1.0"}, {"version": "2.0"})
    assert describe(entry)


# --- En qué versión sale cada tarea ----------------------------------------------------------


def test_any_task_goes_in_a_planned_release_even_a_done_one(team, scrum):
    release = new_release(team, scrum)
    parent = new_task(team, scrum, "Con subtareas")
    new_task(team, scrum, "Subtarea", parent=parent)
    done = done_task(team, scrum, "Hecha")
    version = done.version

    assert ship(team, parent, release) and ship(team, done, release)
    assert not ship(team, done, release)
    assert done.version == version + 1
    assert releases.release_loads([release])[release.id] == releases.ReleaseLoad(tasks=2, done=1)
    assert ship(team, done, None) and done.version_proyecto is None


def test_a_task_does_not_go_in_another_projects_release(app, team, scrum):
    foreign = new_release(team, new_project(team, "tec", metodologia="KANBAN"))
    task = new_task(team, scrum)

    with pytest.raises(ProjectRuleError, match="ya no admite tareas"):
        service.set_release(task, foreign.id, actor=who(team, "tec"))

    db.session.rollback()
    task.version_proyecto_id = foreign.id

    # Tampoco si alguien se saltara el servicio.
    with pytest.raises(IntegrityError):
        db.session.flush()

    db.session.rollback()


def test_the_release_is_a_field_that_can_be_changed_and_undone(team, scrum):
    release, actor = new_release(team, scrum), who(team, "tec")
    task = new_task(team, scrum)
    change = change_field(task, "release", {"valor": release.id}, actor=actor, version=task.version)
    db.session.commit()
    assert task.version_proyecto == release

    undo_change(task, change.undo, actor=actor)
    db.session.commit()
    assert task.version_proyecto is None


def test_many_tasks_go_in_a_release_at_once(team, scrum):
    release = new_release(team, scrum)
    tasks = [new_task(team, scrum, f"Tarea {n}") for n in range(3)]
    result = change_tasks(
        scrum,
        {t.public_id: t.version for t in tasks},
        "release",
        release.id,
        actor=who(team, "tec"),
    )
    db.session.commit()

    assert len(result.changed) == 3
    assert releases.release_loads([release])[release.id].tasks == 3


# --- Notas -----------------------------------------------------------------------------------


def test_the_notes_group_what_is_done_by_type(team, scrum):
    release = new_release(team, scrum)
    bug = done_task(team, scrum, "Se cierra solo", release, tipo_id=kind("ERROR"))
    story = done_task(team, scrum, "Pedir vacaciones", release, tipo_id=kind("HISTORIA"))
    plain = done_task(team, scrum, "# Ordenar - textos", release)
    done_task(team, scrum, "Salida", release, tipo_id=kind("HITO"), fecha_fin="2026-12-01")
    ship(team, new_task(team, scrum, "Falta"), release)
    cancelled = new_task(team, scrum, "Cancelada")
    move(team, cancelled, TaskCategory.CANCELADA)
    ship(team, cancelled, release)

    assert releases.generated_notes(releases.release_tasks(release)) == (
        f"## Novedades\n- Pedir vacaciones ({story.codigo})\n\n"
        f"## Errores corregidos\n- Se cierra solo ({bug.codigo})\n\n"
        f"## Otros cambios\n- # Ordenar - textos ({plain.codigo})"
    )


def test_note_blocks_only_understand_headings_and_lists():
    assert releases.note_blocks("## Uno\n- a\n* b\n\n- c\nTexto <b>\n#sin espacio\n") == [
        ("titulo", ["Uno"]),
        ("lista", ["a", "b"]),
        ("lista", ["c"]),
        ("texto", ["Texto <b>", "#sin espacio"]),
    ]


def test_untouched_notes_keep_following_the_tasks_and_corrected_ones_do_not(team, scrum):
    release, actor = new_release(team, scrum), who(team, "tec")
    done_task(team, scrum, "Primera", release)
    generated = releases.generated_notes(releases.release_tasks(release))

    # Con los saltos de línea que envía un navegador.
    assert not releases.save_notes(
        release, generated.replace("\n", "\r\n"), actor=actor, expected_version=1
    )
    assert releases.save_notes(release, "A mano", actor=actor, expected_version=1)
    db.session.commit()
    done_task(team, scrum, "Segunda", release)
    assert releases.release_notes(release, releases.release_tasks(release)) == "A mano"

    assert releases.save_notes(release, None, actor=actor, expected_version=2)
    db.session.commit()
    assert "Segunda" in releases.release_notes(release, releases.release_tasks(release))


@pytest.mark.parametrize("text", ["  \n ", "x" * 20001])
def test_empty_or_endless_notes_are_not_saved(team, scrum, text):
    release = new_release(team, scrum)

    with pytest.raises(ProjectDataError):
        releases.save_notes(release, text, actor=who(team, "tec"), expected_version=1)


# --- Publicar y descartar --------------------------------------------------------------------


def test_publishing_freezes_the_notes_and_moves_what_is_left(team, scrum):
    release, following = new_release(team, scrum), new_release(team, scrum, "1.1")
    ready = done_task(team, scrum, "Lista", release)
    left = new_task(team, scrum, "Falta")
    ship(team, left, release)

    with pytest.raises(ProjectRuleError, match="Elige a dónde pasa"):
        releases.publish_release(release, None, actor=who(team, "tec"))

    db.session.rollback()
    assert publish(team, release, following.id) == 1
    assert (release.estado, left.version_proyecto) == (ReleaseState.PUBLICADA, following)
    assert release.notas == f"## Otros cambios\n- Lista ({ready.codigo})"

    ready.titulo = "Renombrada"
    db.session.commit()
    assert "Renombrada" not in releases.release_notes(release, releases.release_tasks(release))

    for forbidden in (
        lambda: releases.publish_release(release, 0, actor=who(team, "tec")),
        lambda: releases.discard_release(release, actor=who(team, "tec")),
        lambda: releases.save_notes(release, "x", actor=who(team, "tec"), expected_version=release.version),
        lambda: service.set_release(ready, None, actor=who(team, "tec")),
        lambda: service.set_release(left, release.id, actor=who(team, "tec")),
    ):
        with pytest.raises(ProjectRuleError):
            forbidden()

        db.session.rollback()


def test_a_release_without_done_tasks_is_not_published(team, scrum):
    release = new_release(team, scrum)
    ship(team, new_task(team, scrum), release)

    with pytest.raises(ProjectRuleError, match="no tiene tareas hechas"):
        releases.publish_release(release, 0, actor=who(team, "tec"))


def test_reopening_a_published_task_takes_it_out_and_undoing_puts_it_back(team, scrum):
    release, actor = new_release(team, scrum), who(team, "tec")
    task = done_task(team, scrum, "Lista", release)
    publish(team, release)
    done = task.estado_id
    db.session.refresh(task)
    change = change_field(
        task,
        "status",
        {"valor": state_of(scrum, TaskCategory.EN_CURSO)},
        actor=actor,
        version=task.version,
    )
    db.session.commit()
    assert task.version_proyecto is None

    undo_change(task, change.undo, actor=actor)
    db.session.commit()
    assert (task.estado_id, task.version_proyecto) == (done, release)


def test_discarding_leaves_its_tasks_without_release(team, scrum):
    release = new_release(team, scrum)
    task = new_task(team, scrum)
    ship(team, task, release)

    assert releases.discard_release(release, actor=who(team, "tec")) == 1
    db.session.commit()
    assert task.version_proyecto is None
    assert releases.list_releases(scrum) == []
    assert all(describe(entry) for entry in events(scrum))


def test_two_people_publishing_at_once_publish_it_only_once(app, team, scrum):
    release = new_release(team, scrum)
    done_task(team, scrum, "Lista", release)
    number = release.numero
    project_id = scrum.id
    db.session.commit()

    def publish_it(key):
        project = db.session.get(type(scrum), project_id)
        releases.publish_release(
            releases.get_release(project, number), 0, actor=who(team, key)
        )

    outcomes = run_in_threads(
        app, [lambda: publish_it("tec"), lambda: publish_it("admin")], (ProjectRuleError,)
    )

    assert sorted(outcomes) == sorted(["ok", "La versión 1.0 ya está publicada."])


def test_publishing_decides_with_what_others_changed_while_it_waited(app, team, scrum):
    """La página ya leyó las tareas y las versiones: lo que otra persona cambie antes de publicar
    vale igual."""
    release, following = new_release(team, scrum), new_release(team, scrum, "1.1")
    done_task(team, scrum, "Lista", release)
    done_task(team, scrum, "Otra", following)
    reopened = done_task(team, scrum, "Reabierta", release)
    project_id, reopened_id, following_id = scrum.id, reopened.id, following.id
    doing = state_of(scrum, TaskCategory.EN_CURSO)
    seen = releases.release_tasks(release), releases.planned_releases(scrum)
    assert all(task.terminada for task in seen[0])

    def meanwhile():
        actor = who(team, "admin")
        service.change_state(db.session.get(Tarea, reopened_id), doing, actor=actor)
        project = db.session.get(type(scrum), project_id)
        releases.publish_release(releases.get_release(project, 2), 0, actor=actor)

    assert run_in_threads(app, [meanwhile], (ProjectRuleError,)) == ["ok"]

    with pytest.raises(ProjectRuleError, match="Elige a dónde pasa"):
        releases.publish_release(release, following_id, actor=who(team, "tec"))

    db.session.rollback()
    assert publish(team, release) == 1
    assert reopened.version_proyecto is None


def test_a_read_only_project_does_not_change_its_releases(team, scrum):
    release = new_release(team, scrum)
    set_archived(scrum, True, actor=who(team, "tec"))
    db.session.commit()

    with pytest.raises(ProjectRuleError):
        releases.discard_release(release, actor=who(team, "tec"))


def test_changing_the_method_keeps_the_releases_out_of_sight(team, scrum):
    release = new_release(team, scrum)
    task = done_task(team, scrum, "Lista", release)
    update_project(
        scrum, raw(metodologia="CLASICO"), actor=who(team, "tec"), expected_version=scrum.version
    )
    db.session.commit()

    with pytest.raises(ProjectRuleError, match="Scrum y Kanban"):
        releases.publish_release(release, 0, actor=who(team, "tec"))

    db.session.rollback()
    assert task.version_proyecto == release


# --- El aviso y la sugerencia de resolver ----------------------------------------------------


def test_publishing_tells_who_attends_the_ticket_and_suggests_resolving(app, team, catalog, scrum):
    number = make_ticket(app, catalog, team["req"]["id"], title="No imprime")
    ticket = ticket_by_public_id(number)
    assign_technician(ticket, team["tec2"]["id"], actor=who(team, "sup"))
    release = new_release(team, scrum)
    task = new_task(team, scrum, "Arreglar la impresión")
    link_ticket(task, ticket, actor=who(team, "tec"))
    ship(team, task, release)
    assert released_fix(ticket) is None

    move(team, task)
    assert released_fix(ticket) is None

    publish(team, release)
    assert released_fix(ticket) == task.codigo

    # Otra tarea del mismo ticket que todavía falta.
    other = new_task(team, scrum, "Falta el manual")
    link_ticket(other, ticket, actor=who(team, "tec"))
    db.session.commit()
    assert released_fix(ticket) is None
    assert db.session.scalar(db.select(db.func.count(TareaTicket.id))) == 2
    assert "VERSION_PUBLICADA" not in notice_types(team, "req") + notice_types(team, "tec")

    # No nombra el proyecto: quien atiende el ticket puede no verlo.
    notice = notices(team, "tec2")[-1]
    assert (notice.tipo_evento, notice.ticket_id) == ("VERSION_PUBLICADA", ticket.id)
    assert scrum.nombre not in notice.mensaje
