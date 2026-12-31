"""Los errores que un ticket le escala a un proyecto y su revisión, sin pantallas (docs/06, RN-219
y RN-220)."""

import pytest
from sqlalchemy.exc import IntegrityError

from src.ticketnode.extensions import db
from src.ticketnode.models import (
    ErrorEscalado,
    ProjectEvent,
    ProjectState,
    ReportState,
    StateAction,
    Tarea,
    TareaTicket,
)
from src.ticketnode.projects.base import ProjectDataError, ProjectRuleError
from src.ticketnode.projects.history import describe
from src.ticketnode.projects.service import (
    ACTIONS,
    change_state,
    set_archived,
    set_receives_errors,
    update_project,
)
from src.ticketnode.projects.sprints import create_sprint
from src.ticketnode.tasks import triage
from src.ticketnode.tasks.links import link_ticket
from src.ticketnode.tickets.history import describe_history_changes
from src.ticketnode.tickets.service import list_ticket_history
from tests import group_helpers, project_helpers
from tests.project_helpers import new_project, project_audit, raw, who
from tests.resolution_helpers import act, close_reason
from tests.task_helpers import event_names, events, new_task, notice_types, notices
from tests.ticket_helpers import make_ticket, run_in_threads, ticket_by_public_id

people = group_helpers.people
team = project_helpers.team


@pytest.fixture()
def number(app, team, catalog):
    return make_ticket(app, catalog, team["req"]["id"], title="Se cierra al guardar")


@pytest.fixture()
def project(app, team, number):
    """El proyecto Scrum de Diego (`tec`), que recibe errores. Valentina (`tec2`) no participa."""
    with app.app_context():
        project = new_project(team, "tec", metodologia="SCRUM")
        receive(team, project)

        yield project


def receive(team, project, receives=True) -> None:
    set_receives_errors(project, receives, actor=who(team, "tec"))
    db.session.commit()


def report(team, number, project, *, by="tec2", title="Se cierra al guardar") -> ErrorEscalado:
    entry = triage.report_error(
        ticket_by_public_id(number),
        project.id,
        {"titulo": title, "descripcion": "Al pulsar «Guardar»."},
        actor=who(team, by),
    )
    db.session.commit()

    return entry


def told(number, viewer) -> list[str]:
    return [
        entry.tipo_evento
        for entry in list_ticket_history(ticket_by_public_id(number), viewer)
        if entry.tipo_evento.startswith("ERROR_") and describe_history_changes(entry)
    ]


# --- Recibir errores -------------------------------------------------------------------------


def test_a_project_receives_errors_only_if_whoever_manages_it_allows_it(team, number, project):
    assert triage.receiving_projects() == [project]
    receive(team, project, False)
    assert triage.receiving_projects() == []
    assert [entry.valor_nuevo for entry in project_audit()[-2:]] == [
        {"recibe_errores": "Sí"},
        {"recibe_errores": "No"},
    ]
    assert not set_receives_errors(project, False, actor=who(team, "tec"))

    with pytest.raises(ProjectRuleError, match="no recibe errores"):
        report(team, number, project)


@pytest.mark.parametrize("method", ["CLASICO", "PERSONAL"])
def test_a_project_without_releases_does_not_receive_errors(app, team, method):
    with app.app_context(), pytest.raises(ProjectRuleError, match="Scrum y Kanban"):
        set_receives_errors(
            new_project(team, "tec", metodologia=method), True, actor=who(team, "tec")
        )


def test_a_read_only_project_receives_nothing(team, number, project):
    set_archived(project, True, actor=who(team, "tec"))
    db.session.commit()

    assert triage.receiving_projects() == []


# --- Escalar ---------------------------------------------------------------------------------


def test_anyone_of_the_staff_escalates_and_nothing_is_created_yet(team, number, project):
    entry = report(team, number, project)

    assert triage.pending_reports(project) == [entry]
    assert triage.reports_of_ticket(ticket_by_public_id(number)) == [entry]
    assert db.session.scalar(db.select(db.func.count(Tarea.id))) == 0
    assert event_names(project)[-1] == ProjectEvent.ERROR_RECIBIDO
    assert told(number, who(team, "tec2")) == ["ERROR_ESCALADO"]
    # El Solicitante no se entera de lo que pasa por dentro.
    assert told(number, who(team, "req")) == []

    notice = notices(team, "tec")[-1]
    assert (notice.tipo_evento, notice.proyecto_id) == ("ERROR_RECIBIDO", project.id)
    assert "ERROR_RECIBIDO" not in notice_types(team, "tec2")


@pytest.mark.parametrize(
    ("values", "field"),
    [({"titulo": " "}, "titulo"), ({"titulo": "x", "descripcion": "x" * 10001}, "descripcion")],
)
def test_a_report_needs_a_title_and_a_reasonable_description(team, number, project, values, field):
    with pytest.raises(ProjectDataError) as problem:
        triage.report_error(
            ticket_by_public_id(number), project.id, values, actor=who(team, "tec2")
        )

    assert list(problem.value.problems) == [field]


def test_a_ticket_waits_for_one_answer_at_a_time(team, number, project):
    first = report(team, number, project)

    with pytest.raises(ProjectRuleError, match="ya tiene un error por revisar"):
        report(team, number, project)

    db.session.rollback()
    db.session.add(
        ErrorEscalado(
            proyecto_id=project.id,
            ticket_id=first.ticket_id,
            titulo="Otro",
            escalado_por_usuario_id=team["tec"]["id"],
        )
    )

    # Tampoco si alguien se saltara el servicio.
    with pytest.raises(IntegrityError):
        db.session.flush()

    db.session.rollback()
    triage.reject_report(first, "No es de aquí", actor=who(team, "tec"))
    db.session.commit()
    assert report(team, number, project).pendiente


def test_two_people_escalating_at_once_leave_one_report(app, team, number, project):
    project_id = project.id
    db.session.commit()

    def escalate(key):
        triage.report_error(
            ticket_by_public_id(number), project_id, {"titulo": "Falla"}, actor=who(team, key)
        )

    outcomes = run_in_threads(
        app, [lambda: escalate("tec"), lambda: escalate("tec2")], (ProjectRuleError,)
    )

    assert outcomes.count("ok") == 1
    assert len(triage.pending_reports(project)) == 1


def test_a_closed_ticket_does_not_escalate(team, number, project):
    act(
        number,
        team["admin"]["id"],
        StateAction.CIERRE_DIRECTO,
        close_reason_id=close_reason("CANCELACION").id,
    )

    with pytest.raises(ProjectRuleError, match="está cerrado"):
        report(team, number, project)


# --- Revisar ---------------------------------------------------------------------------------


def test_accepting_creates_the_task_linked_to_the_ticket(team, number, project):
    entry = report(team, number, project)
    sprint = create_sprint(
        project,
        {"nombre": "Sprint 1", "fecha_inicio": "2026-12-01", "fecha_fin": "2026-12-14"},
        actor=who(team, "tec"),
    )
    task = triage.accept_report(entry, sprint.id, actor=who(team, "tec"))
    db.session.commit()
    ticket = ticket_by_public_id(number)

    assert (task.titulo, task.descripcion) == ("Se cierra al guardar", "Al pulsar «Guardar».")
    assert (task.tipo.codigo, task.prioridad_id) == ("ERROR", ticket.prioridad_id)
    assert (task.sprint, entry.tarea) == (sprint, task)
    assert (entry.estado, entry.revisado_por.username) == (ReportState.ACEPTADO, team["tec"]["username"])
    assert db.session.scalar(db.select(TareaTicket.ticket_id)) == ticket.id
    # En el ticket ya se ve como tarea vinculada.
    assert triage.reports_of_ticket(ticket) == []
    assert triage.reviewed_reports(project) == [entry]
    assert notices(team, "tec2")[-1].titulo == "Error aceptado"
    assert all(describe(e) for e in events(project))


def test_joining_uses_the_task_that_already_existed(team, number, project):
    entry = report(team, number, project)
    task = new_task(team, project, "La misma falla")
    foreign = new_task(team, new_project(team, "tec", metodologia="KANBAN"), "Ajena")

    for wrong in (None, foreign):
        with pytest.raises(ProjectRuleError, match="no existe en este proyecto"):
            triage.join_report(entry, wrong, actor=who(team, "tec"))

        db.session.rollback()

    # Aunque ya estuviera vinculada.
    link_ticket(task, ticket_by_public_id(number), actor=who(team, "tec"))
    triage.join_report(entry, task, actor=who(team, "tec"))
    db.session.commit()

    assert entry.tarea == task
    assert db.session.scalar(db.select(db.func.count(TareaTicket.id))) == 1


def test_rejecting_needs_a_reason_that_the_ticket_shows(team, number, project):
    entry = report(team, number, project)

    with pytest.raises(ProjectRuleError, match="Escribe el motivo"):
        triage.reject_report(entry, "  ", actor=who(team, "tec"))

    triage.reject_report(entry, "Es del proveedor", actor=who(team, "tec"))
    db.session.commit()

    assert (entry.estado, entry.motivo_rechazo) == (ReportState.RECHAZADO, "Es del proveedor")
    assert triage.reports_of_ticket(ticket_by_public_id(number)) == [entry]
    assert sorted(told(number, who(team, "tec2"))) == ["ERROR_ESCALADO", "ERROR_RECHAZADO"]
    assert notices(team, "tec2")[-1].titulo == "Error rechazado"

    with pytest.raises(ProjectRuleError, match="ya fue rechazado"):
        triage.accept_report(entry, None, actor=who(team, "tec"))


def test_two_people_reviewing_at_once_do_not_create_two_tasks(app, team, number, project):
    entry_id, project_id = report(team, number, project).id, project.id
    db.session.commit()

    def accept(key):
        found = triage.get_report(db.session.get(type(project), project_id), entry_id)
        triage.accept_report(found, None, actor=who(team, key))

    outcomes = run_in_threads(
        app, [lambda: accept("tec"), lambda: accept("admin")], (ProjectRuleError,)
    )

    assert sorted(outcomes) == sorted(["ok", "Ese error ya fue aceptado."])
    assert db.session.scalar(db.select(db.func.count(Tarea.id))) == 1


# --- Lo que espera no se pierde --------------------------------------------------------------


def test_what_waits_has_to_be_reviewed_before_the_project_ends(team, number, project):
    entry, actor = report(team, number, project), who(team, "tec")
    change_state(project, ACTIONS["start"], actor=actor)
    db.session.commit()

    for forbidden in (
        lambda: change_state(project, ACTIONS["complete"], actor=actor),
        lambda: change_state(project, ACTIONS["cancel"], actor=actor, reason="Ya no"),
        lambda: set_archived(project, True, actor=actor),
        lambda: update_project(
            project, raw(metodologia="CLASICO"), actor=actor, expected_version=project.version
        ),
    ):
        with pytest.raises(ProjectRuleError, match="revisar los errores"):
            forbidden()

        db.session.rollback()

    # Pausarlo sí: se puede revisar igual. Y dejar de recibir no toca lo que ya llegó.
    receive(team, project, False)
    assert triage.pending_reports(project) == [entry]
    triage.reject_report(entry, "No", actor=actor)
    change_state(project, ACTIONS["complete"], actor=actor)
    db.session.commit()
    assert project.estado == ProjectState.COMPLETADO
