"""El registro de riesgos, supuestos, problemas y decisiones (EVO-56; docs/06, RN-246 a RN-249)."""

import re
from datetime import UTC, date, datetime, timedelta
from itertools import product

import pytest
from sqlalchemy import text as sql
from sqlalchemy import update as sql_update
from sqlalchemy.exc import IntegrityError

from src.ticketnode.extensions import db
from src.ticketnode.formatting import local_day
from src.ticketnode.models import RaidLevel, RegistroRaid, Tarea, User
from src.ticketnode.models.registro_raid import MAX_RAID_TEXT_LENGTH, RAID_KINDS
from src.ticketnode.projects.base import ProjectDataError, ProjectRuleError
from src.ticketnode.projects.history import describe
from src.ticketnode.projects.members import adjust_memberships, remove_member
from src.ticketnode.projects.raid import (
    RAID_VIEWS,
    RaidFilters,
    close_raid,
    get_raid,
    level_expression,
    list_raid,
    open_threats,
    raid_counts,
    register_raid,
    reopen_raid,
    update_raid,
)
from src.ticketnode.projects.service import (
    ACTIONS,
    change_state,
    delete_project,
    set_archived,
)
from src.ticketnode.scheduler import run_once, run_raid_reviews
from src.ticketnode.security import can_edit_raid
from src.ticketnode.sla.periods import current_time
from tests import group_helpers, project_helpers
from tests.project_helpers import member_of, new_project, team_project, who
from tests.task_helpers import (
    assignees,
    event_names,
    events,
    load_project,
    new_task,
    notice_types,
    notices,
)
from tests.test_pages_smoke import QueryCounter
from tests.ticket_helpers import login, plain_text, run_in_threads, text

people = group_helpers.people
team = project_helpers.team

# Un lunes laboral, muy adelante: las fechas de revisión no pueden ser pasadas.
MONDAY = date(2030, 11, 18)


@pytest.fixture()
def ctx(app, team):
    with app.app_context():
        yield team


@pytest.fixture()
def private(app, team):
    """El proyecto privado de Diego (`tec`), con Valentina (`tec2`) como Miembro."""
    with app.app_context():
        return new_project(team, "tec", members=("tec2",)).public_id


def data(kind="RIESGO", **changes) -> dict:
    measures = {"RIESGO": {"probabilidad": "2", "impacto": "3"}, "PROBLEMA": {"impacto": "2"}}

    return {"titulo": "Que falle el proveedor", **measures.get(kind, {}), **changes}


def register(team, project, kind="RIESGO", by="tec", to=None, **changes) -> RegistroRaid:
    if to:
        changes["responsable_id"] = str(team[to]["id"])

    item = register_raid(project, kind, data(kind, **changes), actor=who(team, by))
    db.session.commit()

    return item


def change(team, item, by="tec", version=None, **changes) -> bool:
    raw = {
        "titulo": item.titulo,
        "detalle": item.detalle,
        "respuesta": item.respuesta,
        "probabilidad": str(item.probabilidad or ""),
        "impacto": str(item.impacto or ""),
        "responsable_id": str(item.responsable_id or ""),
        "fecha_revision": str(item.fecha_revision or ""),
    }
    changed = update_raid(
        item, raw | changes, actor=who(team, by), expected_version=version or item.version
    )
    db.session.commit()

    return changed


def close(team, item, outcome="DESCARTADO", by="tec") -> None:
    close_raid(
        item, outcome, "Ya pasó.", actor=who(team, by), expected_version=item.version
    )
    db.session.commit()


def review(day=MONDAY) -> int:
    count, failures = run_raid_reviews(datetime(day.year, day.month, day.day, 15, tzinfo=UTC))
    assert failures == 0

    return count


def set_review(item, day) -> None:
    db.session.execute(
        db.update(RegistroRaid).where(RegistroRaid.id == item.id).values(fecha_revision=day)
    )
    db.session.commit()


# --- El nivel ---------------------------------------------------------------------------------


def test_the_level_is_the_same_in_python_and_in_sql(ctx, private):
    project = load_project(private)

    for odds, impact in product("123", repeat=2):
        register(ctx, project, probabilidad=odds, impacto=impact)

    for impact in "123":
        register(ctx, project, "PROBLEMA", impacto=impact)

    register(ctx, project, "SUPUESTO")
    rows = db.session.execute(db.select(RegistroRaid, level_expression())).all()

    assert len(rows) == 13
    assert all(item.nivel == level for item, level in rows)
    by_measures = {
        (item.probabilidad, item.impacto): item.nivel for item, _level in rows if item.probabilidad
    }
    assert {key for key, level in by_measures.items() if level == RaidLevel.ALTO} == {(2, 3), (3, 2), (3, 3)}
    assert {key for key, level in by_measures.items() if level == RaidLevel.BAJO} == {(1, 1), (1, 2), (2, 1)}


# --- Registrar y cambiar ----------------------------------------------------------------------


def test_registering_says_who_has_it_and_tells_them(ctx, private):
    project = load_project(private)
    item = register(ctx, project, to="tec2", fecha_revision=MONDAY.isoformat(), detalle=" ", respuesta="Otro")

    assert (item.numero, item.nombre, item.estado_nombre, item.detalle) == (1, "Riesgo 1", "Abierto", None)
    assert register(ctx, project, "DECISION", to="tec").nombre == "Decisión 2"
    assert describe(events(project)[0]) == [
        "Probabilidad: Media",
        "Impacto: Alto",
        f"A cargo de: {who(ctx, 'tec2').nombre} {who(ctx, 'tec2').apellido}",
        "Revisar el: 18-11-2030",
    ]
    assert events(project)[0].raid == item
    assert notice_types(ctx, "tec2") == ["RAID_ASIGNADO"]
    # Quien se lo deja a sí mismo ya lo sabe.
    assert notice_types(ctx, "tec") == []


@pytest.mark.parametrize(
    ("kind", "change", "fields"),
    [
        ("RIESGO", {"titulo": " ", "probabilidad": "", "impacto": "4"}, {"titulo", "probabilidad", "impacto"}),
        ("PROBLEMA", {"impacto": "alto"}, {"impacto"}),
        ("SUPUESTO", {"titulo": "x" * 201}, {"titulo"}),
        ("SUPUESTO", {"detalle": "x" * (MAX_RAID_TEXT_LENGTH + 1)}, {"detalle"}),
        ("DECISION", {"tomada": True}, {"respuesta"}),
        ("DECISION", {"fecha_revision": "2020-01-01"}, {"fecha_revision"}),
        ("DECISION", {"fecha_revision": "mañana"}, {"fecha_revision"}),
        ("DECISION", {"responsable_id": "x"}, {"responsable_id"}),
        ("DECISION", {"responsable_id": "999999"}, {"responsable_id"}),
    ],
)
def test_what_is_wrong_is_told_with_its_field(ctx, private, kind, change, fields):
    with pytest.raises(ProjectDataError) as error:
        register_raid(load_project(private), kind, data(kind) | change, actor=who(ctx, "tec"))

    assert set(error.value.problems) == fields


def test_only_who_participates_can_have_it(ctx, private):
    with pytest.raises(ProjectDataError):
        register(ctx, load_project(private), to="admin")


def test_measures_that_are_not_of_its_kind_are_ignored(ctx, private):
    item = register(ctx, load_project(private), "SUPUESTO", probabilidad="3", impacto="3")

    assert (item.probabilidad, item.impacto, item.nivel) == (None, None, None)


def test_a_decision_already_taken_is_born_closed(ctx, private):
    project = load_project(private)
    item = register(ctx, project, "DECISION", to="tec2", tomada=True, respuesta="Sale más barato")

    assert (item.estado_nombre, item.abierto, item.cerrado_por.id) == ("Tomada", False, ctx["tec"]["id"])
    assert notice_types(ctx, "tec2") == []
    # Solo una decisión: un riesgo no puede nacer cerrado.
    assert register(ctx, project, tomada=True, respuesta="No").abierto


def test_changing_it_keeps_its_story(ctx, private):
    project = load_project(private)
    item = register(ctx, project, respuesta="Uno")

    assert change(ctx, item, impacto="1", respuesta="Dos", responsable_id=str(ctx["tec2"]["id"]))
    assert not change(ctx, item)
    assert item.version == 2 and item.nivel == RaidLevel.BAJO
    assert describe(events(project)[-1]) == [
        "Qué se hará: texto actualizado",
        "Impacto: Alto → Bajo",
        f"A cargo de: {who(ctx, 'tec2').nombre} {who(ctx, 'tec2').apellido}",
    ]
    assert notice_types(ctx, "tec2") == ["RAID_ASIGNADO"]

    # Otro cambio no vuelve a avisar.
    change(ctx, item, impacto="2")
    assert notice_types(ctx, "tec2") == ["RAID_ASIGNADO"]


def test_a_review_that_passed_does_not_get_in_the_way(ctx, private):
    """Corregir el título no obliga a cambiar una fecha que ya pasó; elegir otra pasada, sí."""
    item = register(ctx, load_project(private))
    set_review(item, date(2026, 1, 5))

    assert change(ctx, item, titulo="Otro título")

    with pytest.raises(ProjectDataError):
        change(ctx, item, fecha_revision="2026-01-06")


# --- Cerrar y volver a abrir ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "outcome"),
    [(kind.value, state.value) for kind, info in RAID_KINDS.items() for state in info.outcomes],
)
def test_each_kind_ends_in_its_own_way(ctx, private, kind, outcome):
    item = register(ctx, load_project(private), kind)
    close(ctx, item, outcome)

    assert not item.abierto
    assert item.estado_nombre == RAID_KINDS[kind].states[outcome]
    assert item.resultado == "Ya pasó." and item.fecha_cierre is not None


def test_closing_asks_how_it_ended(ctx, private):
    project = load_project(private)
    item = register(ctx, project)

    for outcome, result, fields in (
        ("RESUELTO", "Bien", {"estado"}),
        ("ABIERTO", "", {"estado", "resultado"}),
        (None, "x" * (MAX_RAID_TEXT_LENGTH + 1), {"estado", "resultado"}),
    ):
        with pytest.raises(ProjectDataError) as error:
            close_raid(item, outcome, result, actor=who(ctx, "tec"), expected_version=1)

        assert set(error.value.problems) == fields

    close(ctx, item, "OCURRIDO")
    assert describe(events(project)[-1]) == ["Estado: Abierto → Ocurrió", "En qué quedó: Ya pasó."]

    for forbidden in (lambda: close(ctx, item), lambda: change(ctx, item, titulo="Otro")):
        with pytest.raises(ProjectRuleError, match="ya está cerrado"):
            forbidden()

        db.session.rollback()


def test_opening_it_again_forgets_the_ending_but_not_its_story(ctx, private):
    project = load_project(private)
    item = register(ctx, project, to="tec2")
    close(ctx, item)
    remove_member(project, member_of(project, ctx, "tec2"), actor=who(ctx, "tec"))
    db.session.commit()

    reopen_raid(item, actor=who(ctx, "tec"))
    db.session.commit()
    # Quien lo tenía ya no participa.
    assert (item.abierto, item.resultado, item.cerrado_por_usuario_id, item.responsable_id) == (True, None, None, None)
    assert [name for name in event_names(project) if name.startswith("RAID")] == [
        "RAID_REGISTRADO",
        "RAID_CERRADO",
        "RAID_REABIERTO",
    ]

    with pytest.raises(ProjectRuleError):
        reopen_raid(item, actor=who(ctx, "tec"))


def test_two_people_at_once_do_not_step_on_each_other(app, team, private):
    with app.app_context():
        register(team, load_project(private))

    def close_it():
        item = get_raid(load_project(private), 1)
        close_raid(item, "DESCARTADO", "Ya no.", actor=who(team, "tec"), expected_version=1)

    def edit_it():
        item = get_raid(load_project(private), 1)
        update_raid(item, data(titulo="Otro"), actor=who(team, "tec"), expected_version=1)

    outcomes = run_in_threads(app, [close_it, edit_it], (ProjectRuleError,))
    assert outcomes.count("ok") == 1


def test_it_decides_with_what_is_saved_and_not_with_what_it_had_read(app, ctx, private):
    """La página ya leyó el elemento y a las personas; otra persona saca a Valentina antes de que
    se le deje a cargo."""
    project = load_project(private)
    item = register(ctx, project)
    assert member_of(project, ctx, "tec2") and item.abierto

    def remove():
        other = load_project(private)
        remove_member(other, member_of(other, ctx, "tec2"), actor=who(ctx, "tec"))

    assert run_in_threads(app, [remove], (ProjectRuleError,)) == ["ok"]

    with pytest.raises(ProjectDataError):
        change(ctx, item, responsable_id=str(ctx["tec2"]["id"]))


def test_who_leaves_hands_over_what_the_others_just_changed(app, ctx, private):
    """La página de quitar ya leyó lo que esa persona tenía; mientras tanto, otra lo cambia. Quien
    lo abrió antes de que cambiara de manos no puede pisarlo."""
    project = load_project(private)
    item, task = register(ctx, project, to="tec2"), new_task(ctx, project, to=("tec2",))
    member = member_of(project, ctx, "tec2")
    assert (item.version, task.version) == (1, 1)

    with db.engine.begin() as other:
        for model in (RegistroRaid, Tarea):
            other.execute(sql_update(model).values(version=2, titulo="Cambiado"))

    remove_member(project, member, actor=who(ctx, "tec"), reassign_to=ctx["tec"]["id"])
    db.session.commit()

    assert (item.version, task.version) == (3, 3)
    assert item.responsable_id == ctx["tec"]["id"] and assignees(task) == [ctx["tec"]["username"]]


def test_a_finished_project_is_only_read(ctx, private):
    project = load_project(private)
    item = register(ctx, project)
    for slug in ("start", "complete"):
        change_state(project, ACTIONS[slug], actor=who(ctx, "tec"), reason=None)

    db.session.commit()

    for forbidden in (
        lambda: register(ctx, project),
        lambda: change(ctx, item, titulo="Tarde"),
        lambda: close(ctx, item),
    ):
        with pytest.raises(ProjectRuleError):
            forbidden()

        db.session.rollback()

    with pytest.raises(ProjectRuleError):
        delete_project(project, actor=who(ctx, "admin"))


@pytest.mark.parametrize(
    ("change", "constraint"),
    [
        ({"estado": "RESUELTO", "fecha_cierre": datetime.now(UTC), "cerrado_por_usuario_id": 1}, "estado"),
        ({"titulo": " "}, "titulo_no_vacio"),
        ({"respuesta": "\n"}, "textos_no_vacios"),
        ({"probabilidad": None}, "medidas"),
        ({"impacto": 4}, "medidas"),
        ({"estado": "OCURRIDO"}, "cierre"),
        ({"resultado": "Bien"}, "cierre"),
    ],
)
def test_the_database_keeps_them_coherent(ctx, private, change, constraint):
    values = {"titulo": "Uno", "tipo": "RIESGO", "probabilidad": 1, "impacto": 1, "numero": 1} | change
    db.session.add(
        RegistroRaid(proyecto_id=load_project(private).id, usuario_creacion_id=ctx["tec"]["id"], **values)
    )

    with pytest.raises(IntegrityError, match=f"ck_registro_raid_{constraint}"):
        db.session.flush()

    db.session.rollback()


# --- Verlo ------------------------------------------------------------------------------------


def test_the_worst_goes_first_and_the_counts_match_the_lists(ctx, private):
    project = load_project(private)
    today = local_day(current_time())
    low = register(ctx, project, probabilidad="1", impacto="1", to="tec")
    soon = register(ctx, project, fecha_revision=(today + timedelta(1)).isoformat())
    later = register(ctx, project, "PROBLEMA", impacto="3", to="tec2")
    decision = register(ctx, project, "DECISION", fecha_revision=today.isoformat())
    gone = register(ctx, project)
    close(ctx, gone)
    user = who(ctx, "tec")

    def found(kind=None, view="abiertos"):
        page = list_raid(project, RaidFilters(kind, view), 1, user=user, today=today)

        return [item.numero for item in page.items]

    assert found() == [soon.numero, later.numero, low.numero, decision.numero]
    assert found(view="revisar") == [decision.numero]
    assert found(view="mios") == [low.numero]
    assert found(view="cerrados") == [gone.numero]
    assert [item.numero for item in open_threats(project, 2)] == [soon.numero, later.numero]

    for kind in (None, *RAID_KINDS):
        for view in RAID_VIEWS:
            by_kind, by_view = raid_counts(project, RaidFilters(kind, view), user=user, today=today)
            assert by_view[view] == len(found(kind, view))
            assert sum(by_kind.values()) == len(found(None, view))


# --- Quien sale del proyecto ------------------------------------------------------------------


def test_who_leaves_hands_over_what_they_had(ctx, private):
    project = load_project(private)
    item, done = register(ctx, project, to="tec2"), register(ctx, project, to="tec2")
    close(ctx, done)
    member = member_of(project, ctx, "tec2")

    with pytest.raises(ProjectRuleError, match="trabajo sin terminar"):
        remove_member(project, member, actor=who(ctx, "tec"))

    db.session.rollback()
    remove_member(project, member, actor=who(ctx, "tec"), reassign_to=ctx["tec"]["id"])
    db.session.commit()
    # Lo cerrado sigue diciendo quién lo tuvo.
    assert (item.responsable_id, done.responsable_id) == (ctx["tec"]["id"], ctx["tec2"]["id"])


def test_who_stops_being_staff_leaves_it_without_anyone(ctx, private):
    item = register(ctx, load_project(private), to="tec2")
    user = who(ctx, "tec2")
    user.rol_id = who(ctx, "req").rol_id
    db.session.flush()
    db.session.expire(user, ["rol"])
    adjust_memberships(user, actor=who(ctx, "admin"), reason="Cambio de área")
    db.session.commit()

    assert (item.responsable_id, item.version) == (None, 2)


# --- El recordatorio --------------------------------------------------------------------------


def test_it_is_told_once_for_each_date(ctx, private):
    project = load_project(private)
    item = register(ctx, project, to="tec2", fecha_revision=MONDAY.isoformat())
    version, edited = item.version, item.fecha_modificacion

    assert (review(MONDAY - timedelta(days=3)), review(), review(MONDAY + timedelta(days=1))) == (0, 1, 0)
    assert notice_types(ctx, "tec2") == ["RAID_ASIGNADO", "RAID_POR_REVISAR"]
    assert "Toca revisar «Que falle el proveedor»" in notices(ctx, "tec2")[-1].mensaje
    db.session.expire_all()
    assert (item.version, item.fecha_modificacion) == (version, edited)

    # Otra fecha es otro aviso.
    change(ctx, item, fecha_revision=(MONDAY + timedelta(days=7)).isoformat())
    assert (review(MONDAY + timedelta(days=1)), review(MONDAY + timedelta(days=7))) == (0, 1)


def test_several_are_one_notice_and_nobody_in_charge_means_the_lead(ctx, private):
    project = load_project(private)

    for _ in range(2):
        register(ctx, project, by="tec2", fecha_revision=MONDAY.isoformat())

    assert review() == 2
    assert notice_types(ctx, "tec") == ["RAID_POR_REVISAR"] and notice_types(ctx, "tec2") == []
    assert "Hay 2 riesgos, problemas o decisiones" in notices(ctx, "tec")[0].mensaje


def test_an_inactive_person_is_replaced_by_the_lead(ctx, private):
    register(ctx, load_project(private), to="tec2", fecha_revision=MONDAY.isoformat())
    db.session.execute(db.update(User).where(User.id == ctx["tec2"]["id"]).values(activo=False))
    db.session.commit()

    assert review() == 1
    assert notice_types(ctx, "tec") == ["RAID_POR_REVISAR"]


@pytest.mark.parametrize("why", ["closed", "archived", "completed", "day off", "module off"])
def test_what_does_not_need_a_review_is_left_alone(app, ctx, private, why):
    project = load_project(private)
    item = register(ctx, project, fecha_revision=MONDAY.isoformat())
    day = MONDAY

    if why == "closed":
        close(ctx, item)
    elif why == "archived":
        set_archived(project, True, actor=who(ctx, "tec"))
    elif why == "completed":
        for slug in ("start", "complete"):
            change_state(project, ACTIONS[slug], actor=who(ctx, "tec"), reason=None)
    elif why == "day off":
        day = MONDAY + timedelta(days=5)
    else:
        app.config["PROJECTS_ENABLED"] = False

    db.session.commit()
    assert review(day) == 0


def test_two_schedulers_tell_it_only_once(app, team, private):
    with app.app_context():
        register(team, load_project(private), to="tec2", fecha_revision=MONDAY.isoformat())

    assert run_in_threads(app, [review, review]) == ["ok", "ok"]

    with app.app_context():
        assert notice_types(team, "tec2").count("RAID_POR_REVISAR") == 1


def test_the_whole_run_counts_them(ctx, private):
    item = register(ctx, load_project(private), to="tec2", fecha_revision=MONDAY.isoformat())
    result = run_once(datetime(MONDAY.year, MONDAY.month, MONDAY.day, 15, tzinfo=UTC))

    assert (result.reviews, result.failures) == (1, 0)
    db.session.refresh(item)
    assert item.revision_avisada == MONDAY


# --- Las pantallas ----------------------------------------------------------------------------


def test_who_may_change_each_one(ctx):
    """Quien gestiona, todo; quien participa, lo que registró o tiene a su cargo."""
    project = team_project(ctx, members=("tec", "tec2"))
    mine = register(ctx, project, by="tec")
    theirs = register(ctx, project, by="sup", to="tec2")

    def allowed(item):
        return {key for key in ("req", "tec", "tec2", "sup", "admin") if can_edit_raid(who(ctx, key), item)}

    assert allowed(mine) == {"tec", "sup", "admin"}
    assert allowed(theirs) == {"tec2", "sup", "admin"}


@pytest.mark.parametrize(
    ("key", "read", "new", "edit"),
    [
        ("tec", 200, 200, 200),
        ("tec2", 200, 200, 403),
        ("admin", 200, 200, 200),
        ("sup", 404, 404, 404),
        ("req", 403, 403, 403),
    ],
)
def test_the_routes_ask_for_it(client, app, team, private, key, read, new, edit):
    with app.app_context():
        register(team, load_project(private))

    login(client, team[key])
    url = f"/projects/{private}/raid"

    for path, expected in {
        "": read,
        "/1": read,
        "/new": new,
        "/1/edit": edit,
        "/1/close": edit,
        "/1/reopen": edit,
    }.items():
        assert client.get(url + path).status_code == expected, path

    if read == 200:
        assert client.get(f"{url}/2").status_code == 404
        assert (f"{url}/1/edit" in text(client.get(f"{url}/1"))) == (edit == 200)


def test_from_a_risk_to_the_problem_it_left(client, team, private):
    login(client, team["tec"])
    url = f"/projects/{private}/raid"
    assert "Nada pendiente en el registro" in text(client.get(url))

    empty = text(client.post(f"{url}/new?tipo=RIESGO", data={"titulo": "Que <b>falle</b>"}))
    assert "Elige qué tan probable es." in empty and "Que &lt;b&gt;falle&lt;/b&gt;" in empty

    done = client.post(
        f"{url}/new?tipo=RIESGO",
        data=data(titulo="Que <b>falle</b>", responsable_id=str(team["tec2"]["id"])),
        follow_redirects=True,
    )
    assert "Riesgo 1 quedó en el registro." in text(done) and "Que &lt;b&gt;falle&lt;/b&gt;" in text(done)
    # Está a la vista en el Resumen, en el informe y en el historial.
    for page in ("", "/report", "/history"):
        assert "Que &lt;b&gt;falle&lt;/b&gt;" in text(client.get(f"/projects/{private}{page}"))

    assert "Elige en qué quedó." in text(client.post(f"{url}/1/close", data={"version": 1}))
    closed = client.post(
        f"{url}/1/close",
        data={"estado": "OCURRIDO", "resultado": "Falló hoy", "version": 1},
        follow_redirects=True,
    )
    assert "tipo=PROBLEMA&amp;desde=1" in text(closed)

    form = text(client.get(f"{url}/new?tipo=PROBLEMA&desde=1"))
    assert "Falló hoy</textarea>" in form
    assert re.findall(r'<option\s+value="(\d+)"\s+selected', form) == ["3", str(team["tec2"]["id"])]
    assert "probabilidad" not in form

    assert client.post(f"{url}/1/reopen").status_code == 302
    assert "volvió a abrir Riesgo 1" in plain_text(client.get(f"{url}/1"))


def test_the_edit_form_shows_everything_that_is_saved(client, app, team, private):
    """Guardar sin tocar nada no cambia nada: ni las medidas ni quién está a cargo."""
    with app.app_context():
        register(
            team, load_project(private), to="tec2", fecha_revision=MONDAY.isoformat(), detalle="Uno", respuesta="Dos"
        )

    login(client, team["tec"])
    page = text(client.get(f"/projects/{private}/raid/1/edit"))
    chosen = re.findall(r'<option\s+value="(\d+)"\s+selected', page)
    assert chosen == ["2", "3", str(team["tec2"]["id"])]
    assert 'value="2030-11-18"' in page and "Uno</textarea>" in page and "Dos</textarea>" in page


def test_a_late_change_is_not_saved(client, app, team, private):
    with app.app_context():
        change(team, register(team, load_project(private)), titulo="Otro")

    login(client, team["tec"])
    url = f"/projects/{private}/raid/1"
    late = client.post(f"{url}/edit", data=data(titulo="Tarde", version=1), follow_redirects=True)
    assert "Otra persona cambió Riesgo 1" in text(late) and "Tarde" not in text(late)


def test_removing_a_person_asks_who_goes_on(client, app, team, private):
    with app.app_context():
        project = load_project(private)
        register(team, project, to="tec2")
        new_task(team, project, "Pendiente", to=("tec2",))
        member = member_of(project, team, "tec2").id

    login(client, team["tec"])
    page = plain_text(client.get(f"/projects/{private}/members/{member}/remove"))
    assert "una tarea sin terminar y 1 del registro a su cargo" in page
    assert "Riesgo 1: Que falle el proveedor" in page and "Pasar su trabajo a" in page


def test_the_list_always_costs_the_same(client, app, team, private):
    login(client, team["tec"])

    def count() -> int:
        with app.app_context(), QueryCounter() as counter:
            assert client.get(f"/projects/{private}/raid").status_code == 200

        return counter.count

    with app.app_context():
        register(team, load_project(private), to="tec2")

    count()
    before = count()

    with app.app_context():
        for key in ("tec", "tec2", "tec"):
            register(team, load_project(private), "PROBLEMA", by=key, to=key)

    assert count() == before


@pytest.mark.parametrize("query", ["?tipo=NADA&ver=NADA", "?page=99", "?tipo=RIESGO&ver=cerrados&page=x", "?ver=mios"])
def test_strange_filters_do_not_break_it(client, app, team, private, query):
    with app.app_context():
        register(team, load_project(private))

    login(client, team["tec"])
    assert client.get(f"/projects/{private}/raid{query}").status_code == 200
    assert client.get(f"/projects/{private}/raid/new?tipo=NADA&desde=99").status_code == 200


@pytest.mark.parametrize(
    ("event", "where"),
    [
        ("RAID_ASIGNADO", "/raid?ver=mios"),
        ("RAID_POR_REVISAR", "/raid?ver=revisar"),
        ("ERROR_RECIBIDO", "/triage"),
        # Abría la revisión de errores, que un proyecto clásico no tiene.
        ("ESTADO_POR_PUBLICAR", ""),
    ],
)
def test_each_notice_opens_its_page(client, app, team, private, event, where):
    with app.app_context():
        notice = db.session.execute(
            sql(
                "INSERT INTO notificaciones (usuario_id, proyecto_id, tipo_evento, mensaje) "
                "VALUES (:user, :project, :event, 'Aviso') RETURNING id"
            ),
            {"user": team["tec"]["id"], "project": load_project(private).id, "event": event},
        ).scalar()
        db.session.commit()

    login(client, team["tec"])
    response = client.post(f"/notifications/{notice}/open")
    assert response.headers["Location"].endswith(f"/projects/{private}{where}")
