"""Las reglas de un proyecto y su motor (EVO-57; docs/06, RN-250 a RN-254)."""

from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy.exc import IntegrityError

from src.ticketnode.extensions import db
from src.ticketnode.formatting import local_day
from src.ticketnode.models import (
    FieldType,
    Prioridad,
    ProjectHistory,
    Tarea,
    TaskCategory,
    TipoTarea,
)
from src.ticketnode.models.automatizacion import RuleRunImmutableError
from src.ticketnode.projects.base import ProjectDataError, ProjectRuleError
from src.ticketnode.projects.fields import archive_field
from src.ticketnode.projects.history import shown_event
from src.ticketnode.projects.labels import archive_label
from src.ticketnode.projects.members import remove_member
from src.ticketnode.projects.rules import (
    add_rule,
    get_rule,
    list_rules,
    raw_rule,
    remove_rule,
    stale_parts,
    switch_rule,
    update_rule,
)
from src.ticketnode.projects.service import (
    ACTIONS,
    change_state,
    delete_project,
)
from src.ticketnode.projects.sprints import create_sprint
from src.ticketnode.scheduler import run_once, run_overdue_rules
from src.ticketnode.sla.periods import current_time
from src.ticketnode.tasks import automation, service
from src.ticketnode.tasks.automation import (
    MAX_RUNS,
    matches,
    matching_conditions,
    try_rule,
)
from src.ticketnode.tasks.bulk import change_tasks
from src.ticketnode.tasks.changes import change_field, undo_change
from src.ticketnode.tasks.links import create_task_for_ticket
from tests import group_helpers, project_helpers
from tests.automation_helpers import new_rule, runs
from tests.project_helpers import member_of, new_project, project_audit, who
from tests.task_helpers import (
    assignees,
    events,
    load_project,
    move,
    new_field,
    new_label,
    new_task,
    notice_types,
    notices,
    state_of,
    update,
)
from tests.ticket_helpers import (
    make_ticket,
    run_in_threads,
    ticket_by_public_id,
)

people = group_helpers.people
team = project_helpers.team

TODO, DOING, DONE = TaskCategory.POR_HACER, TaskCategory.EN_CURSO, TaskCategory.HECHA


@pytest.fixture()
def ctx(app, team):
    with app.app_context():
        yield team


@pytest.fixture()
def private(app, team):
    """El proyecto privado de Diego (`tec`), con Valentina (`tec2`) como Miembro."""
    with app.app_context():
        return new_project(team, "tec", members=("tec2",)).public_id


@pytest.fixture()
def scrum(app, team):
    with app.app_context():
        return new_project(team, "tec", members=("tec2",), metodologia="SCRUM").public_id


def priority(code) -> Prioridad:
    return db.session.scalar(db.select(Prioridad).where(Prioridad.codigo == code))


def today() -> date:
    return local_day(current_time())


def at(day) -> datetime:
    return datetime(day.year, day.month, day.day, 15, tzinfo=UTC)


def set_end(task, day) -> None:
    db.session.execute(db.update(Tarea).where(Tarea.id == task.id).values(fecha_fin=day))
    db.session.commit()


# --- Definirlas -------------------------------------------------------------------------------


def test_a_new_rule_does_nothing_until_it_is_on(ctx, private):
    project = load_project(private)
    rule = new_rule(ctx, project, on=False)
    task = new_task(ctx, project)
    move(ctx, task)
    assert runs() == [] and not rule.encendida

    switch_rule(rule, True, actor=who(ctx, "tec"))
    move(ctx, task, TODO)
    move(ctx, task, by="tec2")
    assert len(runs(rule)) == 1
    assert rule.encendida_desde == today()
    assert [entry.accion for entry in project_audit()][-2:] == ["PROYECTO_REGLAS_MODIFICADAS"] * 2


@pytest.mark.parametrize(
    ("change", "field"),
    [
        ({"nombre": "  "}, "nombre"),
        ({"nombre": "x" * 81}, "nombre"),
        ({"nombre": "AVISAR"}, "nombre"),
        ({"evento": ""}, "evento"),
        ({"evento": "CATEGORIA:OTRA"}, "evento"),
        ({"accion_aviso": ""}, "accion_estado"),
        ({"accion_estado": "999999"}, "accion_estado"),
        ({"condicion_tipo": "999999"}, "condicion_tipo"),
        ({"condicion_campo": "1:2"}, "condicion_campo"),
        ({"accion_sprint": "EN_CURSO"}, "accion_sprint"),
    ],
)
def test_what_is_wrong_is_told_with_its_field(ctx, private, change, field):
    project = load_project(private)
    new_rule(ctx, project)
    data = {"nombre": "Otra", "evento": "ASIGNADA", "accion_aviso": "GESTION", **change}

    with pytest.raises(ProjectDataError) as error:
        add_rule(project, data, actor=who(ctx, "tec"))

    assert set(error.value.problems) == {field}
    db.session.rollback()


def test_a_finished_task_never_goes_to_a_sprint(ctx, scrum):
    with pytest.raises(ProjectDataError) as error:
        new_rule(ctx, load_project(scrum), accion_sprint="PROXIMO")

    assert set(error.value.problems) == {"accion_sprint"}


def test_only_who_participates_can_receive_it(ctx, private):
    with pytest.raises(ProjectDataError):
        new_rule(ctx, load_project(private), accion_responsable=str(ctx["sup"]["id"]))


def full_rule(ctx, project, **changes):
    label = new_label(ctx, project, "Urgente")
    field = new_field(ctx, project, "Sede", FieldType.LISTA, "Norte\nSur")
    option = field.opciones_vigentes[0]

    return new_rule(
        ctx,
        project,
        "Completa",
        **{
            "condicion_tipo": str(db.session.scalar(db.select(TipoTarea.id).limit(1))),
            "condicion_prioridad": str(priority("ALTA").id),
            "condicion_etiqueta": str(label.id),
            "condicion_campo": f"{field.id}:{option.id}",
            "accion_estado": str(state_of(project, DOING)),
            "accion_responsable": str(ctx["tec2"]["id"]),
            "accion_etiqueta": str(label.id),
            "accion_aviso": "SEGUIDORES",
            **changes,
        },
    )


def test_saving_it_untouched_changes_nothing(ctx, private):
    rule = full_rule(ctx, load_project(private))
    before = len(project_audit())

    assert not update_rule(
        rule, raw_rule(rule), actor=who(ctx, "tec"), expected_version=rule.version
    )
    assert len(project_audit()) == before


def test_what_stopped_being_offered_is_kept_when_editing(ctx, private):
    """Lo archivado y quien salió se conservan en la regla, y su página lo cuenta."""
    project = load_project(private)
    rule = full_rule(ctx, project)
    actor = who(ctx, "tec")
    archive_label(project, rule.condicion_etiqueta, actor=actor)
    archive_field(project, rule.condicion_campo, actor=actor)
    remove_member(project, member_of(project, ctx, "tec2"), actor=actor)
    db.session.commit()
    db.session.expire_all()

    assert len(stale_parts(project, rule)) == 3
    assert not update_rule(rule, raw_rule(rule), actor=actor, expected_version=rule.version)
    switch_rule(rule, False, actor=actor)

    with pytest.raises(ProjectRuleError):
        switch_rule(rule, True, actor=actor)


def test_a_rule_that_was_removed_leaves_its_name_free(ctx, private):
    project = load_project(private)
    rule = new_rule(ctx, project)
    remove_rule(rule, actor=who(ctx, "tec"))
    db.session.commit()

    assert get_rule(project, rule.id) is None and list_rules(project) == []
    new_rule(ctx, project)

    with pytest.raises(ProjectRuleError):
        switch_rule(rule, True, actor=who(ctx, "tec"))


def test_two_people_at_once_do_not_step_on_each_other(app, team, private):
    with app.app_context():
        rule_id = new_rule(team, load_project(private)).id

    def rename(name):
        rule = get_rule(load_project(private), rule_id)
        update_rule(
            rule, raw_rule(rule) | {"nombre": name}, actor=who(team, "tec"), expected_version=2
        )

    outcomes = run_in_threads(
        app, [lambda: rename("Una"), lambda: rename("Otra")], (ProjectRuleError,)
    )
    assert outcomes.count("ok") == 1


def test_it_acts_as_it_is_saved_and_not_as_it_had_been_read(app, ctx, private):
    """La página ya leyó la regla; otra persona la apaga antes del cambio."""
    project = load_project(private)
    rule = new_rule(ctx, project)
    task = new_task(ctx, project)
    assert rule.encendida

    def switch_off():
        switch_rule(get_rule(load_project(private), rule.id), False, actor=who(ctx, "tec"))

    assert run_in_threads(app, [switch_off], (ProjectRuleError,)) == ["ok"]
    move(ctx, task)
    assert runs() == []


# --- Qué tareas cumplen las condiciones -------------------------------------------------------


def test_the_conditions_are_the_same_in_python_and_in_sql(ctx, private):
    project = load_project(private)
    red, blue = new_label(ctx, project, "Roja"), new_label(ctx, project, "Azul")
    site = new_field(ctx, project, "Sede", FieldType.LISTA, "Norte\nSur")
    owner = new_field(ctx, project, "Dueño", FieldType.PERSONA)
    ready = new_field(ctx, project, "Lista", FieldType.CASILLA)
    north, south = site.opciones_vigentes
    high = priority("ALTA")
    kind = db.session.scalar(db.select(TipoTarea).where(TipoTarea.codigo != "HITO").limit(1))
    tec, tec2 = str(ctx["tec"]["id"]), str(ctx["tec2"]["id"])

    new_task(ctx, project)
    new_task(ctx, project, label_ids=[red.id], prioridad_id=str(high.id))
    new_task(ctx, project, label_ids=[red.id, blue.id], tipo_id=str(kind.id))
    new_task(ctx, project, custom={site.clave: str(north.id), owner.clave: tec})
    new_task(ctx, project, custom={site.clave: str(south.id), ready.clave: "si"})
    new_task(ctx, project, label_ids=[blue.id], custom={owner.clave: tec2, ready.clave: "si"})

    conditions = [
        {},
        {"condicion_tipo": str(kind.id)},
        {"condicion_prioridad": str(high.id)},
        {"condicion_etiqueta": str(red.id)},
        {"condicion_etiqueta": str(red.id), "condicion_prioridad": str(high.id)},
        {"condicion_campo": f"{site.id}:{north.id}"},
        {"condicion_campo": f"{owner.id}:{tec2}"},
        {"condicion_campo": f"{ready.id}:si"},
        {"condicion_campo": f"{ready.id}:si", "condicion_etiqueta": str(blue.id)},
    ]
    rules = [
        new_rule(ctx, project, f"Regla {number}", **condition)
        for number, condition in enumerate(conditions)
    ]

    def compare() -> list[int]:
        db.session.expire_all()
        tasks = db.session.scalars(db.select(Tarea).order_by(Tarea.id)).all()
        counts = []

        for rule in rules:
            found = set(db.session.scalars(db.select(Tarea.id).where(*matching_conditions(rule))))
            assert found == {task.id for task in tasks if matches(rule, task)}
            counts.append(len(found))

        return counts

    assert compare() == [6, 1, 1, 2, 1, 1, 1, 2, 1]

    archive_label(project, red, actor=who(ctx, "tec"))
    archive_field(project, ready, actor=who(ctx, "tec"))
    db.session.commit()
    assert compare() == [6, 1, 1, 0, 0, 1, 1, 0, 0]


# --- Lo que hacen -----------------------------------------------------------------------------


def test_it_does_everything_in_order_and_says_who_did_it(ctx, private):
    project = load_project(private)
    label = new_label(ctx, project, "Por revisar")
    rule = new_rule(
        ctx,
        project,
        "Pasar a revisión",
        evento="CATEGORIA:EN_CURSO",
        accion_etiqueta=str(label.id),
        accion_responsable=str(ctx["tec2"]["id"]),
        accion_aviso="RESPONSABLES",
    )
    task = new_task(ctx, project, to=("tec",))
    move(ctx, task, DOING)

    assert [each.id for each in task.etiquetas] == [label.id]
    assert assignees(task) == ["tec1", "tec2"]
    (run,) = runs(rule)
    assert run.hecho == [
        "le puso la etiqueta «Por revisar»",
        "la asignó a Valentina Pizarro",
        "avisó a Valentina Pizarro",
    ]
    assert run.omitido == [] and run.usuario_id == ctx["tec"]["id"]

    by_system = [entry for entry in events(project) if entry.actor_tipo == "SISTEMA"]
    assert len(by_system) == 2
    shown = shown_event(by_system[-1])
    assert shown["author"] == "Sistema"
    assert "Pasar a revisión" in str(shown)

    # Una asignación y un aviso de la regla; a quien hizo el cambio, nada.
    assert notice_types(ctx, "tec2") == ["TAREA_ASIGNADA", "AVISO_DE_REGLA"]
    assert notice_types(ctx, "tec") == []


def test_assigning_and_a_ticket_also_start_them(app, ctx, private, catalog):
    project = load_project(private)
    given = new_rule(ctx, project, "Asignada", evento="ASIGNADA", accion_aviso="RESPONSABLES")
    came = new_rule(
        ctx,
        project,
        "Del ticket",
        evento="DESDE_TICKET",
        accion_estado=str(state_of(project, DOING)),
    )
    task = new_task(ctx, project)
    assert runs() == []

    update(ctx, task, to=("tec2",))
    update(ctx, task, to=())
    assert len(runs(given)) == 1

    number = make_ticket(app, catalog, ctx["req"]["id"])
    ticket = ticket_by_public_id(number)
    created = create_task_for_ticket(
        project, {"titulo": "Del ticket"}, ticket, actor=who(ctx, "tec")
    )
    db.session.commit()
    assert created.estado.categoria == DOING and len(runs(came)) == 1


def test_two_rules_that_undo_each_other_stop(ctx, private):
    project = load_project(private)
    doing, todo = state_of(project, DOING), state_of(project, TODO)
    new_rule(ctx, project, "Ida", evento="CATEGORIA:POR_HACER", accion_estado=str(doing))
    new_rule(ctx, project, "Vuelta", evento="CATEGORIA:EN_CURSO", accion_estado=str(todo))
    task = new_task(ctx, project)
    move(ctx, task, DOING)

    # Vuelta la devuelve, Ida la adelanta y Vuelta ya no actúa otra vez.
    assert task.estado.categoria == DOING
    assert [bool(run.hecho) for run in runs()] == [True, True, False]
    assert "no se repite" in runs()[-1].omitido[0][1]


def test_there_is_a_limit_for_one_change(ctx, private):
    project = load_project(private)

    for number in range(MAX_RUNS + 2):
        label = new_label(ctx, project, f"Etiqueta {number}")
        new_rule(ctx, project, f"Regla {number}", accion_etiqueta=str(label.id))

    task = new_task(ctx, project)
    move(ctx, task)

    assert len(task.etiquetas) == MAX_RUNS
    assert [bool(run.hecho) for run in runs()] == [True] * MAX_RUNS + [False] * 2


def test_what_it_cannot_do_never_stops_the_change(ctx, private):
    """La madre no se puede terminar con una subtarea pendiente: la persona sí hizo su cambio, la
    otra acción se hace y queda escrito por qué no lo demás."""
    project = load_project(private)
    rule = new_rule(
        ctx,
        project,
        evento="ASIGNADA",
        accion_estado=str(state_of(project, DONE)),
        accion_aviso="GESTION",
    )
    parent = new_task(ctx, project, "Madre")
    new_task(ctx, project, "Hija", parent=parent)
    update(ctx, parent, to=("tec2",), by="tec2")

    assert assignees(parent) == ["tec2"] and not parent.terminada
    (run,) = runs(rule)
    assert run.hecho == ["avisó a Diego Soto"]
    assert run.omitido[0][0].startswith("Pasarla a")


def test_a_failure_inside_an_action_undoes_only_that_action(ctx, private, monkeypatch):
    project = load_project(private)
    label = new_label(ctx, project, "Roja")
    rule = new_rule(ctx, project, accion_etiqueta=str(label.id), accion_aviso="GESTION")
    task = new_task(ctx, project)

    def broken(*_args, **_kwargs):
        db.session.execute(db.update(Tarea).values(titulo="Perdido"))
        raise ProjectRuleError("No se puede ahora.")

    monkeypatch.setattr(service, "update_task", broken)
    move(ctx, task, by="tec2")
    db.session.expire_all()

    assert task.titulo == "Revisar la red" and task.terminada
    assert runs(rule)[0].omitido == [["Ponerle la etiqueta «Roja»", "No se puede ahora."]]


def test_undoing_a_change_does_not_start_them_again(ctx, private):
    project = load_project(private)
    new_rule(ctx, project, "Vuelta", evento="CATEGORIA:POR_HACER")
    task = new_task(ctx, project)
    actor = who(ctx, "tec")
    change = change_field(
        task, "status", {"valor": state_of(project, DOING)}, actor=actor, version=task.version
    )
    db.session.commit()
    undo_change(task, change.undo, actor=actor)
    db.session.commit()

    assert task.estado.categoria == TODO and runs() == []


def test_several_at_once_are_one_notice(ctx, private):
    project = load_project(private)
    new_rule(ctx, project, accion_responsable=str(ctx["tec2"]["id"]), accion_aviso="GESTION")
    tasks = [new_task(ctx, project, f"Tarea {number}", by="tec2") for number in range(3)]
    result = change_tasks(
        project,
        {task.public_id: task.version for task in tasks},
        "status",
        state_of(project, DONE),
        actor=who(ctx, "tec2"),
    )
    db.session.commit()

    assert len(result.changed) == 3 and len(runs()) == 3
    (notice,) = [n for n in notices(ctx, "tec") if n.tipo_evento == "AVISO_DE_REGLA"]
    assert "3" in notice.titulo + notice.mensaje


def test_the_next_sprint_receives_it(ctx, scrum):
    project = load_project(scrum)
    rule = new_rule(ctx, project, evento="ASIGNADA", accion_sprint="PROXIMO")
    lonely = new_task(ctx, project, to=("tec",))
    assert runs(rule)[0].omitido[0][1] == "No hay un próximo sprint planificado."

    sprint = create_sprint(
        project,
        {"nombre": "Sprint 1", "fecha_inicio": "2030-11-04", "fecha_fin": "2030-11-15"},
        actor=who(ctx, "tec"),
    )
    db.session.commit()
    update(ctx, lonely, to=("tec", "tec2"))
    assert lonely.sprint.id == sprint.id


# --- La prueba --------------------------------------------------------------------------------


def test_trying_it_changes_nothing(ctx, private):
    project = load_project(private)
    label = new_label(ctx, project, "Roja")
    rule = new_rule(ctx, project, accion_etiqueta=str(label.id), accion_aviso="GESTION")
    new_task(ctx, project, "Con ella", label_ids=[label.id])
    new_task(ctx, project, "Sin ella")
    move(ctx, new_task(ctx, project, "Ya hecha", label_ids=[label.id]))
    before = (len(events()), len(runs()), len(notices(ctx, "tec")))

    trial = try_rule(rule)
    assert not db.session.dirty and not db.session.new
    assert trial.total == 2
    assert [
        (task.titulo, [step.blocker for step in steps]) for task, steps in trial.tasks
    ] == [("Sin ella", [None, None]), ("Con ella", ["Ya la tiene.", None])]
    assert (len(events()), len(runs()), len(notices(ctx, "tec"))) == before


# --- Las que vencen ---------------------------------------------------------------------------


def test_what_is_overdue_starts_it_once_for_each_date(ctx, private):
    project = load_project(private)
    rule = new_rule(ctx, project, evento="VENCIDA", accion_aviso="GESTION")
    day = today()
    late, done, old = (new_task(ctx, project, name) for name in ("Tarde", "Hecha", "Vieja"))

    for task, end in ((late, day), (done, day), (old, day - timedelta(days=1))):
        set_end(task, end)

    move(ctx, done)
    assert run_overdue_rules(at(day)) == (0, 0)
    assert run_overdue_rules(at(day + timedelta(days=1))) == (1, 0)
    assert run_overdue_rules(at(day + timedelta(days=2))) == (0, 0)
    (run,) = runs(rule)
    assert run.tarea_id == late.id and run.fecha_vencida == day and run.usuario_id is None

    set_end(late, day + timedelta(days=2))
    assert run_overdue_rules(at(day + timedelta(days=3))) == (1, 0)
    assert notice_types(ctx, "tec").count("AVISO_DE_REGLA") == 2


def test_a_finished_project_is_left_alone(ctx, private):
    project = load_project(private)
    rule = new_rule(ctx, project, evento="VENCIDA")
    set_end(new_task(ctx, project), today())

    for slug in ("start", "complete"):
        change_state(project, ACTIONS[slug], actor=who(ctx, "tec"), reason=None)

    db.session.commit()
    assert run_overdue_rules(at(today() + timedelta(days=1))) == (0, 0)

    with pytest.raises(ProjectRuleError):
        switch_rule(rule, False, actor=who(ctx, "tec"))


def test_two_schedulers_do_it_only_once(app, team, private):
    with app.app_context():
        project = load_project(private)
        new_rule(team, project, evento="VENCIDA")
        set_end(new_task(team, project), today())
        tomorrow = at(today() + timedelta(days=1))

    def schedule():
        assert run_overdue_rules(tomorrow)[1] == 0

    assert run_in_threads(app, [schedule, schedule]) == ["ok", "ok"]

    with app.app_context():
        assert len(runs()) == 1


def test_the_whole_run_counts_them(ctx, private):
    project = load_project(private)
    new_rule(ctx, project, evento="VENCIDA")
    set_end(new_task(ctx, project), today())
    result = run_once(at(today() + timedelta(days=1)))
    assert (result.rules, result.failures) == (1, 0)


# --- La base de datos -------------------------------------------------------------------------


def test_what_they_did_cannot_be_rewritten(ctx, private):
    project = load_project(private)
    new_rule(ctx, project)
    move(ctx, new_task(ctx, project))
    (run,) = runs()
    run.hecho = []

    with pytest.raises(RuleRunImmutableError):
        db.session.flush()

    db.session.rollback()


def test_a_system_event_has_no_person(ctx, private):
    project = load_project(private)
    new_task(ctx, project)

    with pytest.raises(IntegrityError, match="actor"):
        db.session.execute(db.update(ProjectHistory).values(actor_tipo="SISTEMA"))

    db.session.rollback()


def test_an_empty_project_with_rules_can_be_deleted(ctx, private):
    project = load_project(private)
    full_rule(ctx, project)
    delete_project(project, actor=who(ctx, "admin"))
    db.session.commit()
    assert load_project(private) is None


def test_the_engine_does_not_ask_again_for_each_task(ctx, private):
    """En un cambio en grupo, las reglas se leen una sola vez."""
    project = load_project(private)
    new_rule(ctx, project)

    with automation.together():
        batch = automation._open_batch.get()
        first = batch.rules(project.id, automation.RuleEvent.CATEGORIA, DONE)
        assert batch.rules(project.id, automation.RuleEvent.CATEGORIA, DONE) is first
