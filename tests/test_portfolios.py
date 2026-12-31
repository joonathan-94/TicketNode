"""Los portafolios: sus reglas, quién ve qué y sus cifras (docs/06, RN-239 a RN-241). La hoja de ruta
está en `test_roadmap.py` y las pantallas, en `test_portfolio_screens.py`."""

from datetime import timedelta

import pytest

from src.ticketnode.audit import AuditAction
from src.ticketnode.extensions import db
from src.ticketnode.formatting import local_day
from src.ticketnode.models import (
    Portafolio,
    PortafolioProyecto,
    ProjectHealth,
    Proyecto,
    TaskCategory,
    User,
)
from src.ticketnode.projects.base import ProjectDataError, ProjectRuleError
from src.ticketnode.projects.members import remove_member
from src.ticketnode.projects.portfolio_view import (
    portfolios_of,
    summaries_of,
    visible_portfolios_condition,
)
from src.ticketnode.projects.portfolios import (
    create_portfolio,
    project_options,
    set_portfolio_archived,
    update_portfolio,
)
from src.ticketnode.projects.service import (
    ACTIONS,
    change_state,
    delete_project,
    set_archived,
)
from src.ticketnode.security import can_view_portfolio
from src.ticketnode.sla.periods import current_time
from tests import group_helpers, project_helpers
from tests.project_helpers import member_of, new_project, team_project, who
from tests.task_helpers import milestone_type, move, new_task
from tests.test_pages_smoke import QueryCounter
from tests.ticket_helpers import audit_entries, run_in_threads

people = group_helpers.people
team = project_helpers.team


@pytest.fixture()
def ctx(app, team):
    with app.app_context():
        yield team


def today():
    return local_day(current_time())


def day(offset: int) -> str:
    return (today() + timedelta(days=offset)).isoformat()


def new_portfolio(team, *projects, by="sup", name="Modernización", description="") -> Portafolio:
    portfolio = create_portfolio(
        {"nombre": name, "descripcion": description},
        [project.id for project in projects],
        actor=who(team, by),
    )
    db.session.commit()

    return portfolio


def save(team, portfolio, *projects, by="sup", version=None, **changes) -> bool:
    raw = {"nombre": portfolio.nombre, "descripcion": portfolio.descripcion, **changes}
    changed = update_portfolio(
        portfolio,
        raw,
        [project.id for project in projects],
        actor=who(team, by),
        expected_version=version or portfolio.version,
    )
    db.session.commit()

    return changed


def act(team, project, action, by="admin", reason=None) -> None:
    change_state(project, ACTIONS[action], actor=who(team, by), reason=reason)
    db.session.commit()


def linked(portfolio) -> set[str]:
    return set(
        db.session.scalars(
            db.select(Proyecto.nombre)
            .join(PortafolioProyecto, PortafolioProyecto.proyecto_id == Proyecto.id)
            .where(PortafolioProyecto.portafolio_id == portfolio.id)
        )
    )


def summary(team, portfolio, key="sup"):
    return summaries_of([portfolio], who(team, key), today())[portfolio.id]


def names(summary) -> list[str]:
    return [item.project.nombre for item in summary.projects]


def portfolio_audit():
    return [entry for entry in audit_entries() if entry.entidad_tipo == "portafolio"]


# --- Crear y cambiar --------------------------------------------------------------------------


def test_creating_one_with_its_projects(ctx):
    red, web = team_project(ctx, nombre="Red"), team_project(ctx, nombre="Web")
    portfolio = new_portfolio(ctx, web, red, name="  Todo   al día ", description="Uno\r\ny dos")

    assert (portfolio.nombre, portfolio.descripcion) == ("Todo al día", "Uno\ny dos")
    assert linked(portfolio) == {"Red", "Web"}
    [entry] = portfolio_audit()
    assert (entry.accion, entry.detalle) == (AuditAction.PORTAFOLIO_CREADO, "Todo al día")
    assert entry.valor_nuevo["proyectos"] == [f"{red.codigo} · Red", f"{web.codigo} · Web"]


@pytest.mark.parametrize(
    ("raw", "field"),
    [
        ({"nombre": "  "}, "nombre"),
        ({"nombre": "a" * 101}, "nombre"),
        ({"nombre": "Bien", "descripcion": "a" * 501}, "descripcion"),
        ({"nombre": "MODERNIZACIÓN"}, "nombre"),
    ],
)
def test_what_it_does_not_accept(ctx, raw, field):
    new_portfolio(ctx)

    with pytest.raises(ProjectDataError) as error:
        create_portfolio(raw, [], actor=who(ctx, "sup"))

    assert list(error.value.problems) == [field]
    # Sin deshacer nada más: se puede corregir y volver a enviar.
    assert db.session.scalar(db.select(db.func.count(Portafolio.id))) == 1


def test_which_projects_are_offered(ctx):
    mine = team_project(ctx, nombre="Del grupo")
    team_project(ctx, nombre="Terminado")
    old = team_project(ctx, nombre="Archivado")
    set_archived(old, True, actor=who(ctx, "sup"))
    new_project(ctx, "sup", nombre="Personal", metodologia="PERSONAL")
    other = new_project(ctx, "tec", nombre="Privado de Diego")
    db.session.commit()

    assert [name.split(" · ")[1] for name in project_options(who(ctx, "sup")).values()] == [
        "Del grupo", "Terminado"
    ]
    assert other.id in project_options(who(ctx, "admin"))

    for project in (old, other):
        with pytest.raises(ProjectDataError, match="ya no se puede agregar"):
            new_portfolio(ctx, mine, project)

        db.session.rollback()

    assert db.session.scalar(db.select(db.func.count(Portafolio.id))) == 0


def test_one_that_was_archived_afterwards_stays(ctx):
    old, new = team_project(ctx, nombre="Viejo"), team_project(ctx, nombre="Nuevo")
    portfolio = new_portfolio(ctx, old)
    set_archived(old, True, actor=who(ctx, "sup"))
    db.session.commit()

    assert old.id in project_options(who(ctx, "sup"), portfolio)
    assert save(ctx, portfolio, old, new)
    assert linked(portfolio) == {"Viejo", "Nuevo"}


def test_changing_it_records_what_came_in_and_out(ctx):
    red, web = team_project(ctx, nombre="Red"), team_project(ctx, nombre="Web")
    portfolio = new_portfolio(ctx, red)

    assert save(ctx, portfolio, web, nombre="Otro nombre")
    assert (linked(portfolio), portfolio.version) == ({"Web"}, 2)
    entry = portfolio_audit()[-1]
    assert entry.accion == AuditAction.PORTAFOLIO_MODIFICADO
    assert entry.valor_anterior == {
        "nombre": "Modernización", "proyectos_quitados": [f"{red.codigo} · Red"]
    }
    assert entry.valor_nuevo == {
        "nombre": "Otro nombre", "proyectos_agregados": [f"{web.codigo} · Web"]
    }

    # Guardar lo mismo no deja rastro.
    assert not save(ctx, portfolio, web)
    assert (portfolio.version, len(portfolio_audit())) == (2, 2)


def test_what_the_editor_cannot_see_is_kept(ctx):
    mine = team_project(ctx, nombre="Del grupo")
    hidden = new_project(ctx, "tec", nombre="Privado de Diego")
    portfolio = new_portfolio(ctx, mine, hidden, by="admin")

    # No lo ve, así que no pudo decidir quitarlo.
    assert save(ctx, portfolio)
    assert linked(portfolio) == {"Privado de Diego"}
    assert "Diego" not in str(portfolio_audit()[-1].valor_anterior)

    # Quien sí lo ve puede.
    assert save(ctx, portfolio, by="admin")
    assert linked(portfolio) == set()


def test_two_people_editing_the_same_one(ctx):
    portfolio = new_portfolio(ctx)
    save(ctx, portfolio, descripcion="Primera")

    with pytest.raises(ProjectRuleError, match="Otra persona cambió este portafolio"):
        save(ctx, portfolio, version=1, descripcion="Segunda")

    db.session.rollback()
    assert portfolio.descripcion == "Primera"


def test_a_project_can_be_in_several(ctx):
    project = team_project(ctx, nombre="Red")
    new_portfolio(ctx, project, name="Uno")
    gone = new_portfolio(ctx, project, name="Dos")
    assert [item.nombre for item in portfolios_of(project)] == ["Dos", "Uno"]

    set_portfolio_archived(gone, True, actor=who(ctx, "sup"))
    assert [item.nombre for item in portfolios_of(project)] == ["Uno"]


def test_archiving_and_restoring(ctx):
    portfolio = new_portfolio(ctx)
    supervisor = who(ctx, "sup")
    assert set_portfolio_archived(portfolio, True, actor=supervisor)
    assert not set_portfolio_archived(portfolio, True, actor=supervisor)
    db.session.commit()

    # Uno archivado deja libre su nombre, pero entonces no puede volver.
    other = new_portfolio(ctx, name="modernización")

    with pytest.raises(ProjectRuleError, match="ya hay otro portafolio"):
        set_portfolio_archived(portfolio, False, actor=supervisor)

    db.session.rollback()
    set_portfolio_archived(other, True, actor=supervisor)
    assert set_portfolio_archived(portfolio, False, actor=supervisor)
    db.session.commit()
    assert [entry.accion for entry in portfolio_audit()[-2:]] == [
        AuditAction.PORTAFOLIO_ARCHIVADO, AuditAction.PORTAFOLIO_RESTAURADO
    ]


# --- Dos a la vez -----------------------------------------------------------------------------


def test_the_same_name_twice_at_once(app, ctx):
    actor = ctx["sup"]["id"]

    def create():
        create_portfolio({"nombre": "Igual"}, [], actor=db.session.get(User, actor))
        db.session.commit()

    outcomes = run_in_threads(app, [create, create], rule_errors=(ProjectRuleError,))
    assert sorted(map(str, outcomes)).count("ok") == 1, outcomes
    assert db.session.scalar(db.select(db.func.count(Portafolio.id))) == 1


def test_deleting_an_empty_project_takes_it_out(ctx):
    project, kept = team_project(ctx, nombre="Vacío"), team_project(ctx, nombre="Otro")
    portfolio = new_portfolio(ctx, project, kept)
    delete_project(project, actor=who(ctx, "admin"))
    db.session.commit()

    assert linked(portfolio) == {"Otro"}


def test_adding_a_project_while_someone_deletes_it(app, ctx):
    """Gana el que llega primero y el otro lo sabe: nunca un error de la base."""
    project_id = team_project(ctx, nombre="Vacío").id
    supervisor, admin = ctx["sup"]["id"], ctx["admin"]["id"]
    db.session.commit()

    def add():
        create_portfolio({"nombre": "Con él"}, [project_id], actor=db.session.get(User, supervisor))
        db.session.commit()

    def delete():
        project = db.session.get(Proyecto, project_id)

        if project is not None:
            delete_project(project, actor=db.session.get(User, admin))
            db.session.commit()

    run_in_threads(app, [add, delete], rule_errors=(ProjectRuleError,))
    db.session.expire_all()
    assert db.session.get(Proyecto, project_id) is None
    assert db.session.scalar(db.select(db.func.count()).select_from(PortafolioProyecto)) == 0


def test_a_project_that_became_personal_while_choosing(ctx):
    """La lista se vuelve a leer al guardar: no se decide con lo que había en la página."""
    project = new_project(ctx, "sup", nombre="Cambia")
    assert project.id in project_options(who(ctx, "sup"))

    with db.engine.begin() as other:
        other.execute(
            db.update(Proyecto).where(Proyecto.id == project.id).values(metodologia="PERSONAL")
        )

    with pytest.raises(ProjectDataError, match="ya no se puede agregar"):
        create_portfolio({"nombre": "Tarde"}, [project.id], actor=who(ctx, "sup"))


# --- Quién ve qué -----------------------------------------------------------------------------


def test_the_policy_and_the_query_agree(ctx):
    shared = team_project(ctx, members=("tec",), nombre="Con Diego")
    private = new_project(ctx, "tec2", nombre="De Valentina")
    alone = new_project(ctx, "tec2", nombre="Pasó a personal")
    new_portfolio(ctx, shared, by="admin", name="De Diego")
    new_portfolio(ctx, private, by="admin", name="De Valentina")
    new_portfolio(ctx, shared, private, by="admin", name="De los dos")
    new_portfolio(ctx, name="Vacío")
    new_portfolio(ctx, alone, by="admin", name="Solo personal")
    alone.metodologia = "PERSONAL"
    archived = new_portfolio(ctx, shared, private, by="admin", name="Archivado")
    set_portfolio_archived(archived, True, actor=who(ctx, "admin"))
    db.session.commit()
    everything = list(db.session.scalars(db.select(Portafolio)))
    expected = {
        "tec": {"De Diego", "De los dos"},
        "tec2": {"De Valentina", "De los dos"},
        "sup2": {item.nombre for item in everything},
        "admin": {item.nombre for item in everything},
        "req": set(),
    }

    for key, seen in expected.items():
        user = who(ctx, key)
        by_query = set(
            db.session.scalars(
                db.select(Portafolio.nombre).where(visible_portfolios_condition(user))
            )
        )
        by_policy = {item.nombre for item in everything if can_view_portfolio(user, item)}
        assert by_query == by_policy == seen, key


def test_leaving_the_project_is_leaving_the_portfolio(ctx):
    project = team_project(ctx, members=("tec",))
    portfolio = new_portfolio(ctx, project)
    assert can_view_portfolio(who(ctx, "tec"), portfolio)

    remove_member(project, member_of(project, ctx, "tec"), actor=who(ctx, "sup"))
    db.session.commit()
    db.session.expire_all()
    assert not can_view_portfolio(who(ctx, "tec"), portfolio)


def test_the_figures_are_of_what_each_person_sees(ctx):
    seen = team_project(ctx, members=("tec",), nombre="Con Diego", fecha_inicio=day(0), fecha_fin=day(6))
    hidden = new_project(ctx, "tec2", nombre="De Valentina", fecha_inicio=day(0), fecha_fin=day(6))
    move(ctx, new_task(ctx, hidden, by="tec2"), by="tec2")
    new_task(ctx, seen, by="sup")
    portfolio = new_portfolio(ctx, seen, hidden, by="admin")

    for key, found, hidden_count, percent in (
        ("tec", {"Con Diego"}, 1, 0),
        ("sup", {"Con Diego"}, 1, 0),
        ("tec2", {"De Valentina"}, 1, 100),
        ("sup2", set(), 2, 0),
        ("admin", {"Con Diego", "De Valentina"}, 0, 50),
    ):
        shown = summary(ctx, portfolio, key)
        assert (set(names(shown)), shown.hidden, shown.percent) == (found, hidden_count, percent), key


# --- Las cifras -------------------------------------------------------------------------------


def test_each_project_weighs_what_it_lasts(ctx):
    # Un mes entero sin terminar pesa más que un día ya hecho.
    long = team_project(ctx, nombre="Largo", fecha_inicio="2026-11-02", fecha_fin="2026-11-27")
    new_task(ctx, long, by="sup")
    short = team_project(ctx, nombre="Corto", fecha_inicio="2026-11-03", fecha_fin="2026-11-03")
    move(ctx, new_task(ctx, short, by="sup"), by="sup")
    shown = summary(ctx, new_portfolio(ctx, long, short))

    weights = {item.project.nombre: item.weight for item in shown.projects}
    assert weights["Corto"] == 1 and weights["Largo"] >= 18
    assert shown.percent == round(100 / (weights["Largo"] + 1))


def test_what_counts_and_what_does_not(ctx):
    projects = {
        name: team_project(ctx, nombre=name)
        for name in ("Abierto", "Hecho", "Hecho y archivado", "Cancelado", "Archivado a medias")
    }

    for name in ("Hecho", "Hecho y archivado", "Cancelado"):
        act(ctx, projects[name], "start")

    for name in ("Hecho", "Hecho y archivado"):
        act(ctx, projects[name], "complete")

    act(ctx, projects["Cancelado"], "cancel", reason="Ya no hace falta")

    for name in ("Hecho y archivado", "Archivado a medias"):
        set_archived(projects[name], True, actor=who(ctx, "admin"))

    db.session.commit()
    shown = summary(ctx, new_portfolio_with(ctx, projects.values()))

    assert {item.project.nombre for item in shown.counted} == {"Abierto", "Hecho", "Hecho y archivado"}
    # Uno completado vale 100 % aunque no tuviera tareas.
    assert (shown.finished, shown.percent) == (2, 67)


def new_portfolio_with(team, projects):
    """Con los archivados, que ya no se ofrecen: se agregaron antes de archivarlos."""
    portfolio = new_portfolio(team)
    db.session.add_all(
        PortafolioProyecto(portafolio_id=portfolio.id, proyecto_id=project.id)
        for project in projects
    )
    db.session.commit()

    return portfolio


def test_almost_done_is_not_done(ctx):
    done = team_project(ctx, nombre="Largo", fecha_inicio="2026-01-05", fecha_fin="2027-12-30")
    move(ctx, new_task(ctx, done, by="sup"), by="sup")
    left = team_project(ctx, nombre="Corto", fecha_inicio="2026-11-03", fecha_fin="2026-11-03")
    assert summary(ctx, new_portfolio(ctx, done, left)).percent == 99


def test_the_dates_come_from_the_project_or_from_its_tasks(ctx):
    planned = team_project(ctx, nombre="Previsto", fecha_inicio=day(-3), fecha_fin=day(5))
    new_task(ctx, planned, by="sup", fecha_inicio=day(1), fecha_fin=day(12))
    tasks = team_project(ctx, nombre="Por tareas")
    new_task(ctx, tasks, by="sup", fecha_inicio=day(2), fecha_fin=day(4))
    new_task(ctx, tasks, by="sup", fecha_fin=day(9))
    dropped = new_task(ctx, tasks, by="sup", fecha_fin=day(40))
    move(ctx, dropped, TaskCategory.CANCELADA, by="sup")
    late = team_project(ctx, nombre="Vencido", fecha_inicio=day(-9), fecha_fin=day(-2))
    act(ctx, late, "start")
    team_project(ctx, nombre="Sin fechas")
    portfolio = new_portfolio(ctx, *db.session.scalars(db.select(Proyecto)))
    shown = summary(ctx, portfolio)

    # En el orden en que empiezan; el que no tiene fechas, al final.
    assert [
        (item.project.nombre, *(value and value.isoformat() for value in (item.start, item.end, item.until)))
        for item in shown.projects
    ] == [
        ("Vencido", day(-9), day(-2), day(0)),
        ("Previsto", day(-3), day(5), day(12)),
        ("Por tareas", day(2), day(9), None),
        ("Sin fechas", None, None, None),
    ]
    assert shown.end.isoformat() == day(12)


def test_one_that_finished_early_shows_when_it_did(ctx):
    project = team_project(ctx, nombre="Antes", fecha_inicio=day(10), fecha_fin=day(30))
    act(ctx, project, "start")
    act(ctx, project, "complete")
    [item] = summary(ctx, new_portfolio(ctx, project)).projects
    # Nunca al revés, aunque termine antes de su inicio previsto.
    assert item.start == item.end == today() and item.until is None


def test_the_levels_and_the_milestones(ctx):
    late = team_project(ctx, nombre="Tarde")
    new_task(ctx, late, "Vencida", by="sup", fecha_fin=day(-1))
    fine = team_project(ctx, nombre="Bien")
    goal = new_task(ctx, fine, "Meta", by="sup", tipo_id=milestone_type(), fecha_fin=day(20))
    done = new_task(ctx, fine, "Ya", by="sup", tipo_id=milestone_type(), fecha_fin=day(3))
    move(ctx, done, by="sup")

    for project in (late, fine):
        act(ctx, project, "start")

    missed = new_task(ctx, late, "Se pasó", by="sup", tipo_id=milestone_type(), fecha_fin=day(-4))
    shown = summary(ctx, new_portfolio(ctx, late, fine))

    assert shown.levels == [(ProjectHealth.ATRASADO, 1), (ProjectHealth.EN_PLAZO, 1)]
    # El vencido, primero; el cumplido ya no.
    assert [task.id for _project, task in shown.next_milestones(5)] == [missed.id, goal.id]
    assert [task.id for _project, task in shown.next_milestones(1)] == [missed.id]
    assert {item.project.nombre: item.next_milestone.id for item in shown.projects} == {
        "Tarde": missed.id, "Bien": goal.id
    }


def test_a_closed_project_keeps_only_the_milestones_it_met(ctx):
    project = team_project(ctx, nombre="Cancelado")
    met = new_task(ctx, project, "Llegó", by="sup", tipo_id=milestone_type(), fecha_fin=day(-9))
    move(ctx, met, by="sup")
    new_task(ctx, project, "No llegará", by="sup", tipo_id=milestone_type(), fecha_fin=day(9))
    act(ctx, project, "start")
    portfolio = new_portfolio(ctx, project)
    assert len(summary(ctx, portfolio).projects[0].milestones) == 2

    act(ctx, project, "cancel", reason="Sin presupuesto")
    shown = summary(ctx, portfolio)
    assert [task.id for task in shown.projects[0].milestones] == [met.id]
    assert shown.projects[0].next_milestone is None and shown.next_milestones(5) == []


def test_many_cost_the_same_as_one(ctx):
    counts = []
    portfolios = []

    # La primera lee además la configuración.
    for amount in (1, 1, 4):
        for i in range(amount):
            project = team_project(ctx, nombre=f"{len(counts)}-{i}", fecha_inicio=day(0), fecha_fin=day(5))
            new_task(ctx, project, by="sup", tipo_id=milestone_type(), fecha_fin=day(3))
            portfolios.append(new_portfolio(ctx, project, name=f"{len(counts)}-{i}"))

        db.session.commit()
        ids = [portfolio.id for portfolio in portfolios]
        db.session.expire_all()
        user = who(ctx, "sup")
        _ = user.rol.codigo
        found = list(db.session.scalars(db.select(Portafolio).where(Portafolio.id.in_(ids))))

        with QueryCounter() as counter:
            shown = summaries_of(found, user, today())
            assert all(item.next_milestones(3) and item.percent == 0 for item in shown.values())

        counts.append(counter.count)

    assert counts[1] == counts[2]
