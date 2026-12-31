"""Los proyectos de demostración (`seed-demo-projects`)."""

from collections import Counter
from datetime import timedelta

import pytest

from src.ticketnode.extensions import db
from src.ticketnode.formatting import local_day
from src.ticketnode.models import (
    ActualizacionEstado,
    AdminAuditLog,
    Automatizacion,
    Comment,
    DocumentoProyecto,
    DocumentoVersion,
    EjecucionAutomatizacion,
    ErrorEscalado,
    Mencion,
    Notificacion,
    PlantillaProyecto,
    Portafolio,
    ProjectHistory,
    Proyecto,
    RegistroRaid,
    Sprint,
    Tarea,
    TareaDependencia,
    TareaRecurrente,
    TareaSprint,
    TareaTicket,
    TaskCategory,
    Ticket,
    TicketHistory,
    User,
    VersionProyecto,
    VistaGuardada,
)
from src.ticketnode.projects.baselines import compare, list_baselines
from src.ticketnode.projects.portfolio_view import summaries_of
from src.ticketnode.projects.releases import list_releases, release_tasks, unfinished
from src.ticketnode.projects.service import ACTIONS, change_state
from src.ticketnode.projects.sprints import list_sprints, sprint_load
from src.ticketnode.projects.template_use import create_from_template
from src.ticketnode.projects.template_view import views_of
from src.ticketnode.seeds import (
    DemoProjectsError,
    seed_demo_assets,
    seed_demo_groups,
    seed_demo_projects,
    seed_demo_tickets,
    seed_demo_users,
    seed_roles,
)
from src.ticketnode.seeds.demo_assets_data import DEMO_ASSETS
from src.ticketnode.seeds.demo_automation import DEMO_AUTOMATION
from src.ticketnode.seeds.demo_documents import DEMO_PAPERS
from src.ticketnode.seeds.demo_portfolios import DEMO_PORTFOLIOS
from src.ticketnode.seeds.demo_projects import _all_tasks
from src.ticketnode.seeds.demo_projects_data import (
    CERTIFICATION,
    DEMO_PROJECTS,
    DEMO_TICKET_TASKS,
    DONE,
    INVENTORY,
    NETWORK,
    PORTAL,
    RENEWAL,
)
from src.ticketnode.seeds.demo_templates_data import DEMO_TEMPLATES
from src.ticketnode.seeds.demo_tickets_data import DEMO_TICKETS
from src.ticketnode.sla.work_calendar import resolve_work_calendar
from src.ticketnode.tasks.backlog import sprint_tasks
from src.ticketnode.tasks.dependencies import problem_of
from src.ticketnode.tasks.dependency_changes import remove_dependency
from src.ticketnode.tasks.progress import project_progress
from src.ticketnode.tasks.queries import top_level_tasks
from src.ticketnode.tasks.scheduling import load_schedule
from src.ticketnode.tasks.triage import pending_reports, reviewed_reports
from src.ticketnode.tasks.workdays import Workdays
from tests.conftest import NOW
from tests.task_helpers import update

ALL_TASKS = [task for item in DEMO_PROJECTS for task in _all_tasks(item.tasks)]
LINKS = sum(len(task.tickets) + len(task.assets) for task in ALL_TASKS)
WAITS = sum(len(task.waits) for task in ALL_TASKS)


def by_title() -> dict[str, Tarea]:
    return {task.titulo: task for task in db.session.scalars(db.select(Tarea))}


def project(item) -> Proyecto:
    return db.session.scalar(db.select(Proyecto).where(Proyecto.nombre == item.name))


@pytest.fixture()
def loaded(app, seeded, remember):
    result = remember("demo_projects", _load_projects)

    with app.app_context():
        yield result


def _load_projects():
    seed_demo_assets(NOW)

    return seed_demo_projects(NOW)


# --- Los datos -------------------------------------------------------------------------------


def test_the_data_points_to_tickets_and_assets_that_exist_and_repeats_no_title():
    tickets = {ticket.clave for ticket in DEMO_TICKETS}
    assets = {item.code for item in DEMO_ASSETS if item.retired is None}

    assert {key for task in ALL_TASKS for key in task.tickets} <= tickets
    assert {code for task in ALL_TASKS for code in task.assets} <= assets
    assert {item.ticket for item in DEMO_TICKET_TASKS} <= tickets

    for item in DEMO_PROJECTS:
        titles = [task.title for task in _all_tasks(item.tasks)]
        assert len(titles) == len(set(titles))


def test_what_already_happened_is_always_before_today():
    for item in DEMO_PROJECTS:
        assert item.created <= item.start < 0

        for task in _all_tasks(item.tasks):
            days = [day for day, *_ in (*task.moves, *task.comments)]
            days += [entry[0] for entry in (task.progress, task.blocked) if entry]
            assert all(item.created < day < 0 for day in days), task.title
            assert [day for day, _ in task.moves] == sorted(day for day, _ in task.moves)


# --- La carga --------------------------------------------------------------------------------


def test_it_loads_one_project_per_method_and_repeating_it_changes_nothing(loaded):
    audited = db.session.scalar(db.select(db.func.count(AdminAuditLog.id)))
    told = db.session.scalar(db.select(db.func.count(ProjectHistory.id)))
    second = seed_demo_projects(NOW)
    projects = db.session.scalars(db.select(Proyecto)).all()

    assert (loaded.created, loaded.skipped, loaded.warnings) == (5, 0, [])
    assert (loaded.tasks, loaded.linked) == (len(ALL_TASKS), LINKS)
    assert (loaded.ticket_tasks, loaded.dependencies) == (len(DEMO_TICKET_TASKS), WAITS)
    assert second.dependencies == 0
    assert (second.created, second.skipped, second.linked, second.ticket_tasks) == (0, 5, 0, 0)
    assert db.session.scalar(db.select(db.func.count(AdminAuditLog.id))) == audited
    assert db.session.scalar(db.select(db.func.count(ProjectHistory.id))) == told

    assert {p.metodologia for p in projects} == {"CLASICO", "KANBAN", "SCRUM", "PERSONAL"}
    assert {p.estado for p in projects} == {"EN_CURSO"}
    assert {p.nombre for p in projects if p.es_de_equipo} == {RENEWAL.name, NETWORK.name}
    assert [m.usuario.username for m in project(CERTIFICATION).miembros_vigentes] == [
        "valentina.pizarro"
    ]


def test_the_tasks_end_up_where_their_story_says(loaded):
    tasks = by_title()

    for item in ALL_TASKS:
        task = tasks[item.title]
        assert task.estado.nombre == (
            item.moves[-1][1] if item.moves else item.state or "Por hacer"
        )
        assert task.terminada == (bool(item.moves) and item.moves[-1][1] == DONE)
        assert task.bloqueada == (item.blocked is not None)
        assert [step.hecho for step in task.pasos] == [done for _, done in item.steps]
        assert {a.usuario.username for a in task.responsables_vigentes} == set(item.who)

    categories = Counter(task.estado.categoria for task in tasks.values() if task.proyecto_id)
    assert categories[TaskCategory.HECHA] and categories[TaskCategory.EN_CURSO]
    assert tasks["Entrega final a las sucursales"].es_hito


def test_every_date_belongs_to_the_story_and_not_to_the_load(loaded):
    clock = resolve_work_calendar().clock

    for entry in db.session.scalars(db.select(ProjectHistory)):
        assert entry.fecha_hora < NOW, entry.tipo_evento

    for task in db.session.scalars(db.select(Tarea).where(Tarea.proyecto_id.is_not(None))):
        moments = [task.fecha_creacion]
        moments += [a.fecha_asignacion for a in task.responsables_vigentes]
        moments += [task.fecha_modificacion] if task.fecha_modificacion else []
        assert max(moments) < NOW and min(moments) == task.fecha_creacion
        assert clock.is_workday(local_day(task.fecha_creacion))

        for planned in (task.fecha_inicio, task.fecha_fin):
            assert planned is None or clock.is_workday(planned)

        if task.terminada:
            assert task.fecha_inicio_real <= task.fecha_fin_real < local_day(NOW)
            # Nada termina antes que lo que contiene.
            assert all(child.fecha_fin_real <= task.fecha_fin_real for child in children(task))

    for item in db.session.scalars(db.select(Proyecto)):
        assert item.fecha_creacion < NOW - timedelta(days=20)
        assert item.fecha_inicio_real == item.fecha_inicio
        assert all(m.fecha_inicio == item.fecha_creacion for m in item.miembros_vigentes)


def children(task) -> list[Tarea]:
    return db.session.scalars(db.select(Tarea).where(Tarea.tarea_padre_id == task.id)).all()


def test_a_link_with_a_ticket_is_never_older_than_the_ticket(loaded):
    for link in db.session.scalars(db.select(TareaTicket)):
        assert link.ticket.fecha_creacion < link.fecha_vinculo <= NOW
        assert link.fecha_vinculo >= link.tarea.fecha_creacion

    events = db.session.scalars(
        db.select(TicketHistory).where(TicketHistory.tipo_evento.like("%TAREA%"))
    ).all()

    # Cada vínculo y cada tarea del ticket, más las dos que se terminaron.
    assert len(events) == sum(len(task.tickets) for task in ALL_TASKS) + len(DEMO_TICKET_TASKS) + 2
    assert all(event.fecha_hora <= NOW for event in events)


def test_the_conversation_has_its_mentions_but_leaves_no_notices(loaded):
    comments = db.session.scalars(db.select(Comment).where(Comment.tarea_id.is_not(None))).all()
    mentioned = {
        db.session.get(User, mention.usuario_id).username
        for mention in db.session.scalars(db.select(Mencion))
    }

    assert len(comments) == sum(len(task.comments) for task in ALL_TASKS)
    assert all(comment.fecha_creacion < NOW for comment in comments)
    assert mentioned == {"felipe.araya", "marcela.rojas"}
    assert not db.session.scalar(
        db.select(db.func.count(Notificacion.id)).where(Notificacion.tarea_id.is_not(None))
    )


def test_the_shared_views_open_with_the_fields_and_labels_of_their_project(loaded):
    views = {view.nombre: view for view in db.session.scalars(db.select(VistaGuardada))}
    renewal = project(RENEWAL)
    label = next(item for item in renewal.etiquetas if item.nombre == "Compras")
    site = next(item for item in renewal.campos if item.nombre == "Sede")

    assert set(views) == {view.name for item in DEMO_PROJECTS for view in item.views}
    assert all(view.compartida for view in views.values())
    assert views["Compras y entregas"].parametros["etiqueta"] == [str(label.id)]
    assert views["Compras y entregas"].parametros["agrupar"] == [site.clave]


def test_the_dependencies_hold_except_the_one_that_shows_a_problem(loaded):
    found = db.session.scalars(db.select(TareaDependencia)).all()
    problems = [item.sucesora.titulo for item in found if problem_of(item, Workdays())]

    assert len(found) == WAITS
    assert problems == ["Borrar los discos y dar de baja los equipos antiguos"]
    assert all(
        item.fecha_inicio == max(item.sucesora.fecha_creacion, item.predecesora.fecha_creacion)
        for item in found
    )


def test_the_renewal_shows_a_critical_path_and_a_fixed_date(app, loaded):
    renewal = project(RENEWAL)
    schedule = load_schedule(renewal, Workdays())
    tasks = db.session.scalars(
        db.select(Tarea).where(Tarea.proyecto_id == renewal.id).order_by(Tarea.fecha_fin)
    ).all()

    assert [task.titulo for task in tasks if schedule.slack(task.id) == 0][:2] == [
        "Preparar la imagen con los programas de cada área",
        "Renovar NB-0104 (bodega)",
    ]
    assert len(schedule.critical_links) == 4
    assert [task.titulo for task in tasks if task.fecha_fija] == ["Renovar PC-0201 (bodega)"]


def test_the_renewal_is_compared_with_its_approved_plan(loaded):
    renewal = project(RENEWAL)
    (baseline,) = list_baselines(renewal)
    workdays = Workdays()
    comparison = compare(baseline, project_progress(renewal, workdays).nodes, workdays)
    drifts = {task.titulo: comparison.drifts.get(task.id) for task in by_title().values()}

    assert loaded.baselines == 1
    assert (baseline.nota, baseline.fecha_hora < NOW) == ("Plan aprobado", True)
    assert (comparison.end_days, comparison.added) == (2, 0)
    assert drifts["Aprobar el presupuesto"].days == -1
    assert drifts["Comprar la estación de Proyectos"].days == 3
    assert drifts["Renovar PC-0201 (bodega)"].days == 0

    # Las fases van de la primera a la última de sus tareas, también en la línea base.
    for phase in top_level_tasks(renewal):
        inside = [drifts[child.titulo] for child in children(phase)]

        if inside:
            assert (drifts[phase.titulo].start, drifts[phase.titulo].end) == (
                min(drift.start for drift in inside),
                max(drift.end for drift in inside),
            )

    assert seed_demo_projects(NOW).baselines == 0


def test_the_projects_told_how_they_were_going(loaded):
    expected = {item.name: item.updates for item in DEMO_PROJECTS if item.updates}
    assert loaded.updates == sum(map(len, expected.values()))
    today = local_day(NOW)

    for name, updates in expected.items():
        found = db.session.scalar(db.select(Proyecto).where(Proyecto.nombre == name))
        told = list(
            db.session.scalars(
                db.select(ActualizacionEstado)
                .where(ActualizacionEstado.proyecto_id == found.id)
                .order_by(ActualizacionEstado.id)
            )
        )
        assert [entry.texto for entry in told] == [item.text for item in updates]
        days = [local_day(entry.fecha_hora) for entry in told]
        assert days == sorted(days) and found.fecha_inicio <= days[0] and days[-1] < today
        # La semana corre desde la última, para que el recordatorio también se vea.
        assert found.seguimiento_desde == days[-1]


def test_a_project_loaded_before_the_updates_gets_them(loaded):
    db.session.execute(db.delete(ActualizacionEstado))
    db.session.commit()

    assert seed_demo_projects(NOW).updates == loaded.updates
    assert seed_demo_projects(NOW).updates == 0


def test_a_project_loaded_before_gets_its_dependencies_but_not_the_ones_somebody_removed(loaded):
    lead = db.session.scalar(db.select(User).where(User.username == RENEWAL.lead))
    kept, *lost = db.session.scalars(
        db.select(TareaDependencia).where(TareaDependencia.proyecto_id == project(RENEWAL).id)
    ).all()
    remove_dependency(kept, actor=lead)

    for item in lost:
        db.session.delete(item)

    db.session.commit()

    assert seed_demo_projects(NOW).dependencies == len(lost)


def test_the_warehouse_tells_three_sprints(loaded):
    inventory = project(INVENTORY)
    active, planned, closed = list_sprints(inventory)
    tasks, unfinished = sprint_tasks(closed)

    assert loaded.sprints == len(INVENTORY.sprints) + len(PORTAL.sprints)
    assert [s.nombre for s in (closed, active, planned)] == ["Sprint 1", "Sprint 2", "Sprint 3"]
    assert (closed.comprometido, closed.completado) == (21, 13)
    assert (len(tasks), len(unfinished)) == (2, 1)
    # Lo que no se terminó en el primero siguió en el segundo.
    assert unfinished[0].sprint == active
    assert sprint_load(active).done == 1
    assert closed.fecha_iniciado < closed.fecha_terminado <= active.fecha_iniciado < NOW

    for link in db.session.scalars(db.select(TareaSprint)):
        assert link.fecha_inicio < (link.fecha_fin or NOW)
        assert link.fecha_inicio >= db.session.get(Tarea, link.tarea_id).fecha_creacion

    assert seed_demo_projects(NOW).sprints == 0


def test_the_portal_tells_five_closed_sprints(loaded):
    active, planned, *closed = list_sprints(project(PORTAL))
    done = [(int(s.comprometido), int(s.completado)) for s in reversed(closed)]

    # Unos cumplen, uno se queda corto y en otros entra trabajo a mitad de camino.
    assert done == [(13, 8), (16, 13), (16, 18), (15, 7), (16, 19)]
    assert (active.nombre, int(active.comprometido)) == ("Sprint 6", 16)
    assert (sprint_load(active).amount, sprint_load(active).done_amount) == (18, 8)
    assert sprint_load(planned).amount == 13

    for sprint in (active, planned, *closed):
        assert (sprint.fecha_modificacion or sprint.fecha_creacion) < NOW


def test_a_project_loaded_before_the_sprints_gets_them_with_its_points(loaded):
    for model in (TareaSprint, Sprint):
        db.session.execute(db.delete(model))

    entry = by_title()["Como bodeguero, quiero registrar una entrada con la pistola lectora"]
    entry.estimacion = 18
    entry.fecha_creacion = NOW - timedelta(days=30)
    db.session.commit()

    assert seed_demo_projects(NOW).sprints == 3
    closed = list_sprints(project(INVENTORY))[-1]
    first = db.session.scalar(db.select(TareaSprint).where(TareaSprint.sprint_id == closed.id, TareaSprint.tarea_id == entry.id))
    assert closed.comprometido == 21
    assert first.fecha_inicio == entry.fecha_creacion


def test_the_releases_tell_what_came_out_and_what_is_next(loaded):
    shown = {
        item.name: [(r.nombre, r.estado) for r in list_releases(project(item))]
        for item in (INVENTORY, PORTAL)
    }

    assert loaded.releases == len(INVENTORY.releases) + len(PORTAL.releases)
    assert shown[INVENTORY.name] == [
        ("0.2", "PLANIFICADA"),
        ("1.0", "PLANIFICADA"),
        ("0.1", "PUBLICADA"),
    ]
    assert [name for name, _state in shown[PORTAL.name]] == ["1.2", "1.3", "1.1", "1.0"]

    for item in (INVENTORY, PORTAL):
        for release in list_releases(project(item)):
            tasks = release_tasks(release)
            assert release.fecha_creacion < (release.fecha_terminada or NOW) < NOW + timedelta(1)

            if release.publicada:
                # Lo que salió estaba terminado, y se terminó antes de publicarla.
                assert unfinished(tasks) == []
                assert "## Novedades" in release.notas
                assert all(t.fecha_fin_real <= local_day(release.fecha_terminada) for t in tasks)


def test_the_tickets_escalated_two_errors_and_one_waits(loaded):
    inventory = project(INVENTORY)
    (waiting,), (rejected,) = pending_reports(inventory), reviewed_reports(inventory)

    assert loaded.reports == 2
    assert waiting.ticket.fecha_creacion < waiting.fecha_creacion <= NOW
    assert rejected.motivo_rechazo and rejected.fecha_creacion < rejected.fecha_revision <= NOW
    # Solo queda el aviso de lo que espera: el resto ya pasó.
    kinds = db.session.scalars(
        db.select(Notificacion.tipo_evento).where(
            Notificacion.tipo_evento.in_(["ERROR_RECIBIDO", "ERROR_REVISADO", "VERSION_PUBLICADA"])
        )
    ).all()
    assert kinds == ["ERROR_RECIBIDO"]

    again = seed_demo_projects(NOW)
    assert (again.releases, again.reports) == (0, 0)


def test_a_project_loaded_before_the_releases_gets_them(loaded):
    db.session.execute(db.delete(ErrorEscalado))
    db.session.execute(db.update(Tarea).values(version_proyecto_id=None))
    db.session.execute(db.delete(VersionProyecto))
    db.session.execute(db.update(Proyecto).values(recibe_errores=False))
    db.session.commit()

    again = seed_demo_projects(NOW)
    assert (again.releases, again.reports) == (loaded.releases, loaded.reports)


def test_the_projects_bring_their_documents_and_their_register(loaded):
    documents = db.session.scalars(db.select(DocumentoProyecto)).all()
    register = db.session.scalars(db.select(RegistroRaid)).all()

    assert (loaded.documents, len(documents)) == (sum(len(p.documents) for p in DEMO_PAPERS.values()),) * 2
    assert (loaded.register, len(register)) == (sum(len(p.register) for p in DEMO_PAPERS.values()),) * 2
    assert {item.tipo for item in register} == {"RIESGO", "SUPUESTO", "PROBLEMA", "DECISION"}

    for item in register:
        assert item.fecha_creacion <= (item.fecha_cierre or NOW) <= NOW

    for document in documents:
        dates = db.session.scalars(
            db.select(DocumentoVersion.fecha_hora)
            .where(DocumentoVersion.documento_id == document.id)
            .order_by(DocumentoVersion.numero)
        ).all()
        assert len(dates) == document.version and dates == sorted(dates) and dates[-1] <= NOW

    assert not db.session.scalar(
        db.select(db.func.count(Notificacion.id)).where(Notificacion.tipo_evento == "RAID_ASIGNADO")
    )
    again = seed_demo_projects(NOW)
    assert (again.documents, again.register) == (0, 0)


def test_the_projects_bring_their_rules_and_what_repeats(loaded):
    rules = db.session.scalars(db.select(Automatizacion)).all()
    items = db.session.scalars(db.select(TareaRecurrente)).all()
    demos = DEMO_AUTOMATION.values()

    assert (loaded.rules, len(rules)) == (sum(len(d.rules) for d in demos),) * 2
    assert (loaded.recurring, len(items)) == (sum(len(d.recurring) for d in demos),) * 2
    assert {rule.encendida for rule in rules} == {True, False}

    backups = next(item for item in items if "respaldos" in item.titulo)
    created = db.session.scalars(
        db.select(Tarea).where(Tarea.recurrente_id == backups.id).order_by(Tarea.id)
    ).all()
    today = local_day(NOW)
    assert len(created) >= 3 and backups.proxima_fecha > today
    # Todas hechas menos la última, que no está atrasada, y cada una se contó.
    assert [task.terminada for task in created] == [True] * (len(created) - 1) + [False]
    assert created[-1].fecha_fin >= today
    runs = db.session.scalars(db.select(EjecucionAutomatizacion)).all()
    assert [run.tarea_id for run in runs] == [task.id for task in created[:-1]]
    assert all(run.hecho and run.fecha_hora <= NOW for run in runs)

    again = seed_demo_projects(NOW)
    assert (again.rules, again.recurring) == (0, 0)


# --- Lo que falta, lo que ya estaba y lo que alguien cambió ------------------------------------


def test_without_tickets_or_assets_it_loads_and_explains_what_is_missing(app, seeded_catalogs):
    with app.app_context():
        seed_roles()
        seed_demo_users("ContraseñaDemo123!")
        seed_demo_groups()
        result = seed_demo_projects(NOW)

        assert (result.created, result.linked, result.ticket_tasks) == (5, 0, 0)
        assert ["seed-demo-tickets" in result.warnings[0], "seed-demo-assets" in result.warnings[1]] == [
            True,
            True,
        ]


def test_the_assets_loaded_later_are_linked_the_next_time(app, seeded):
    with app.app_context():
        first = seed_demo_projects(NOW)
        seed_demo_assets(NOW)
        second = seed_demo_projects(NOW)

        assert first.linked + second.linked == LINKS
        assert second.linked == sum(len(task.assets) for task in ALL_TASKS)


def test_a_finished_project_is_not_touched_again(loaded):
    lead = db.session.scalar(db.select(User).where(User.username == RENEWAL.lead))
    change_state(project(RENEWAL), ACTIONS["complete"], actor=lead)
    db.session.execute(db.delete(TareaTicket))
    db.session.commit()
    expected = sum(
        len(task.tickets)
        for item in DEMO_PROJECTS
        if item is not RENEWAL
        for task in _all_tasks(item.tasks)
    )

    assert seed_demo_projects(NOW).linked == expected


def test_a_demo_without_hours_gets_them_once(loaded):
    """Quien cargó la demostración antes de la carga por semana la completa con el mismo comando."""
    tasks = by_title()
    switch, point = tasks["Reemplazar el switch de la bodega"], tasks["Punto de red en la sala de reuniones"]
    lead = db.session.scalar(db.select(User).where(User.username == NETWORK.lead))
    # Esta estimación la quitó una persona: no vuelve.
    update({"lead": {"id": lead.id}}, point, by="lead", estimacion="")
    switch.estimacion = None
    db.session.commit()

    assert seed_demo_projects(NOW).estimated == 1
    assert (switch.estimacion, point.estimacion) == (12, None)
    assert seed_demo_projects(NOW).estimated == 0


def test_loading_the_tickets_again_keeps_the_tasks_in_their_history(loaded):
    seed_demo_tickets(now=NOW + timedelta(days=3))
    tickets = db.session.scalars(
        db.select(Ticket).join(TareaTicket, TareaTicket.ticket_id == Ticket.id)
    ).all()

    assert tickets
    assert loaded.ticket_tasks == db.session.scalar(
        db.select(db.func.count(Tarea.id)).where(Tarea.ticket_id.is_not(None))
    )


def test_it_needs_the_demo_users_and_leaves_nothing_loaded(app, seeded_roles, seeded_catalogs):
    with app.app_context():
        with pytest.raises(DemoProjectsError, match="usuarios .* ejecuta antes seed-demo"):
            seed_demo_projects(NOW)

        seed_demo_users("ContraseñaDemo123!")

        with pytest.raises(DemoProjectsError, match="grupos .* ejecuta antes seed-demo"):
            seed_demo_projects(NOW)

        assert not db.session.scalar(db.select(db.func.count(Proyecto.id)))


def test_the_command_reports_and_refuses_production(app, seeded_catalogs):
    with app.app_context():
        seed_roles()
        seed_demo_users("ContraseñaDemo123!")
        seed_demo_groups()

    runner = app.test_cli_runner()
    result = runner.invoke(args=["seed-demo-projects"])

    assert result.exit_code == 0, result.output
    assert f"Proyectos demo creados: 5. Tareas nuevas: {len(ALL_TASKS)}." in result.output

    app.config["APP_ENV"] = "production"
    result = runner.invoke(args=["seed-demo-projects"])

    assert result.exit_code != 0
    assert "producción" in result.output


# --- Los portafolios --------------------------------------------------------------------------


def test_the_demo_portfolios_are_loaded_once(loaded):
    assert loaded.portfolios == len(DEMO_PORTFOLIOS) == 2
    user = db.session.scalar(db.select(User).where(User.username == "marcela.rojas"))
    portfolios = list(db.session.scalars(db.select(Portafolio).order_by(Portafolio.id)))
    shown = summaries_of(portfolios, user, local_day(NOW))

    # El segundo enseña cómo se ve uno con un proyecto ajeno.
    assert [
        ({item.project.nombre for item in shown[each.id].projects}, shown[each.id].hidden)
        for each in portfolios
    ] == [({RENEWAL.name, NETWORK.name, INVENTORY.name}, 0), ({INVENTORY.name}, 1)]

    # Uno que alguien archivó no vuelve.
    portfolios[0].activo = False
    db.session.commit()

    assert seed_demo_projects(NOW).portfolios == 0


# --- Las plantillas ---------------------------------------------------------------------------


def stored_templates() -> list[PlantillaProyecto]:
    return list(db.session.scalars(db.select(PlantillaProyecto).order_by(PlantillaProyecto.id)))


def test_the_demo_templates_are_loaded_once(loaded):
    assert loaded.templates == len(DEMO_TEMPLATES) == 6
    views = {view.template.nombre: view for view in views_of(stored_templates())}

    assert {name: (v.tasks, v.milestones, v.days) for name, v in views.items()} == {
        "Renovación de equipos": (13, 2, 20),
        "Migración de un servidor": (11, 3, 12),
        "Apertura de una sucursal": (16, 4, 35),
        "Mudanza de oficina": (12, 1, 15),
        "Desarrollo de software": (9, 0, 0),
        "Mejora continua": (0, 0, 0),
    }

    # Una que alguien archivó no vuelve.
    stored_templates()[0].activo = False
    db.session.commit()

    assert seed_demo_projects(NOW).templates == 0


def test_each_demo_template_gives_a_plan_that_holds(loaded):
    """Ninguna dependencia nace sin cumplirse, y la programación no movería nada."""
    author = db.session.scalar(db.select(User).where(User.username == "marcela.rojas"))
    workdays = Workdays()

    for template in stored_templates():
        project = create_from_template(
            template,
            {"nombre": f"Con {template.nombre}", "fecha_inicio": "2027-03-01"},
            actor=author,
            member_ids=[],
        )
        links = db.session.scalars(
            db.select(TareaDependencia).where(TareaDependencia.proyecto_id == project.id)
        ).all()

        assert [problem for item in links if (problem := problem_of(item, workdays))] == []
