"""Contar cómo va un proyecto y recordarlo cada semana (docs/06, RN-234 y RN-236)."""

from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import text as sql
from sqlalchemy.exc import IntegrityError

from src.ticketnode.extensions import db
from src.ticketnode.formatting import local_day
from src.ticketnode.models import (
    ActualizacionEstado,
    ProjectHealth,
    ProjectState,
    Proyecto,
    ProyectoMiembro,
    TaskCategory,
)
from src.ticketnode.models.actualizacion_estado import (
    MAX_STATUS_TEXT_LENGTH,
    StatusUpdateImmutableError,
)
from src.ticketnode.projects.base import ProjectDataError, ProjectRuleError
from src.ticketnode.projects.history import describe
from src.ticketnode.projects.service import (
    ACTIONS,
    change_state,
    delete_project,
    set_archived,
    update_project,
)
from src.ticketnode.projects.status_updates import (
    claim_status_pending,
    latest_update,
    latest_updates,
    publish_status,
    status_updates,
)
from src.ticketnode.scheduler import run_once, run_status_reminders
from src.ticketnode.sla.periods import current_time
from tests import group_helpers, project_helpers
from tests.project_helpers import new_project, raw, team_project, who
from tests.task_helpers import (
    event_names,
    events,
    load_project,
    move,
    new_task,
    notice_types,
    notices,
    state_of,
)
from tests.ticket_helpers import login, plain_text, run_in_threads, text

people = group_helpers.people
team = project_helpers.team

# Un lunes laboral.
MONDAY = date(2026, 11, 16)


@pytest.fixture()
def ctx(app, team):
    with app.app_context():
        yield team


@pytest.fixture()
def private(app, team):
    """El proyecto privado y en curso de Diego (`tec`), con Valentina (`tec2`) como Miembro."""
    with app.app_context():
        return start(team, new_project(team, "tec", members=("tec2",)), "tec").public_id


def start(team, project, by="sup"):
    change_state(project, ACTIONS["start"], actor=who(team, by), reason=None)
    db.session.commit()

    return project


def publish(team, project, health="EN_PLAZO", text="Vamos bien.", by="tec"):
    entry = publish_status(project, health, text, actor=who(team, by))
    db.session.commit()

    return entry


def followed_since(project, day) -> None:
    """Como si la última novedad de su estado fuera de ese día."""
    db.session.execute(
        db.update(Proyecto).where(Proyecto.id == project.id).values(seguimiento_desde=day)
    )
    db.session.commit()


def remind(day=MONDAY) -> int:
    count, failures = run_status_reminders(
        datetime(day.year, day.month, day.day, 15, tzinfo=UTC)
    )
    assert failures == 0

    return count


# --- Publicar ---------------------------------------------------------------------------------


def test_it_keeps_what_was_told_and_how_the_project_was(ctx, private):
    project = load_project(private)
    today = local_day(current_time())
    new_task(ctx, project, "Medir", fecha_fin=(today - timedelta(days=9)).isoformat())
    move(ctx, new_task(ctx, project, "Cablear", fecha_fin=today.isoformat()))
    followed_since(project, date(2026, 1, 1))
    version = project.version

    entry = publish(ctx, project, "EN_PLAZO", "  Vamos bien.\r\nFalta poco. ")

    assert (entry.nivel, entry.nivel_calculado, entry.avance) == (
        ProjectHealth.EN_PLAZO,
        ProjectHealth.ATRASADO,
        50,
    )
    assert (entry.texto, entry.usuario_id) == ("Vamos bien.\nFalta poco.", ctx["tec"]["id"])
    assert project.seguimiento_desde == today
    # No pisa lo que otra persona esté editando.
    assert project.version == version
    assert event_names(project)[-1] == "ESTADO_PUBLICADO"
    assert describe(events(project)[-1]) == ["Cómo va: En plazo"]
    # Quien participa lo lee en el proyecto: no recibe un aviso por cada una.
    assert "ESTADO_POR_PUBLICAR" not in notice_types(ctx, "tec2")


@pytest.mark.parametrize(
    ("health", "text", "fields"),
    [
        (None, "", {"salud", "texto"}),
        ("INVENTADA", "Bien.", {"salud"}),
        ("EN_RIESGO", " \n ", {"texto"}),
        ("EN_RIESGO", "x" * (MAX_STATUS_TEXT_LENGTH + 1), {"texto"}),
    ],
)
def test_what_is_missing_is_told_with_its_field(ctx, private, health, text, fields):
    with pytest.raises(ProjectDataError) as error:
        publish_status(load_project(private), health, text, actor=who(ctx, "tec"))

    assert set(error.value.problems) == fields


def test_the_latest_one_of_each_project(ctx, private):
    project = load_project(private)
    other, silent = new_project(ctx, "tec", nombre="Otro"), new_project(ctx, "tec", nombre="Mudo")
    publish(ctx, project, text="Primera")
    publish(ctx, other, text="La del otro")
    publish(ctx, project, "ATRASADO", "Segunda")

    assert {key: entry.texto for key, entry in latest_updates([project, other, silent]).items()} == {
        project.id: "Segunda",
        other.id: "La del otro",
    }
    assert [entry.texto for entry in status_updates(project, 1).items] == ["Segunda", "Primera"]
    assert latest_update(silent) is None


def test_a_finished_or_archived_project_does_not_take_more(ctx, private):
    project = load_project(private)

    set_archived(project, True, actor=who(ctx, "tec"))
    db.session.commit()

    with pytest.raises(ProjectRuleError):
        publish_status(project, "EN_PLAZO", "Bien.", actor=who(ctx, "tec"))

    db.session.rollback()
    set_archived(project, False, actor=who(ctx, "tec"))
    change_state(project, ACTIONS["complete"], actor=who(ctx, "tec"), reason=None)
    db.session.commit()

    with pytest.raises(ProjectRuleError):
        publish_status(project, "EN_PLAZO", "Bien.", actor=who(ctx, "tec"))


def test_it_judges_with_what_somebody_else_has_just_changed(app, ctx, private):
    """Diego tiene el proyecto abierto; Valentina termina y archiva antes de que él publique."""
    project = load_project(private)
    task = new_task(ctx, project, fecha_fin="2026-01-05")
    assert (project.estado, task.estado.categoria) == ("EN_CURSO", TaskCategory.POR_HACER)
    task_id, done = task.id, state_of(project, TaskCategory.HECHA)

    def elsewhere(statement, **values):
        with db.engine.begin() as connection:
            connection.execute(sql(statement), values)

    elsewhere("UPDATE tareas SET estado_id = :done WHERE id = :id", done=done, id=task_id)
    entry = publish_status(project, "EN_PLAZO", "Bien.", actor=who(ctx, "tec"))
    assert (entry.avance, entry.nivel_calculado) == (100, ProjectHealth.EN_PLAZO)
    db.session.rollback()

    project = load_project(private)
    assert not project.archivado
    elsewhere(
        "UPDATE proyectos SET fecha_archivado = now(), usuario_archivado_id = :user "
        "WHERE id = :id",
        user=ctx["tec"]["id"],
        id=project.id,
    )

    with pytest.raises(ProjectRuleError):
        publish_status(project, "EN_PLAZO", "Bien.", actor=who(ctx, "tec"))


def test_nobody_rewrites_what_was_told(ctx, private):
    entry = publish(ctx, load_project(private))
    entry.texto = "Otra cosa"

    with pytest.raises(StatusUpdateImmutableError):
        db.session.flush()

    db.session.rollback()
    db.session.delete(db.session.get(ActualizacionEstado, entry.id))

    with pytest.raises(StatusUpdateImmutableError):
        db.session.flush()

    db.session.rollback()


@pytest.mark.parametrize(
    ("change", "constraint"),
    [
        ({"salud": "BIEN"}, "salud"),
        ({"salud_calculada": "BIEN"}, "calculada"),
        ({"texto": " \n"}, "texto"),
        ({"texto": "x" * (MAX_STATUS_TEXT_LENGTH + 1)}, "texto"),
        ({"avance": 101}, "avance"),
    ],
)
def test_the_database_keeps_them_coherent(ctx, private, change, constraint):
    values = {"salud": "EN_PLAZO", "texto": "Bien.", "avance": 0} | change
    db.session.add(
        ActualizacionEstado(
            proyecto_id=load_project(private).id, usuario_id=ctx["tec"]["id"], **values
        )
    )

    with pytest.raises(IntegrityError, match=f"ck_actualizaciones_estado_{constraint}"):
        db.session.flush()

    db.session.rollback()


def test_a_project_that_told_something_is_never_deleted(ctx, private):
    project = load_project(private)
    publish(ctx, project)

    with pytest.raises(ProjectRuleError):
        delete_project(project, actor=who(ctx, "admin"))

    db.session.rollback()


# --- Las pantallas ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("key", "read", "write"),
    [("tec", 200, 200), ("tec2", 200, 403), ("admin", 200, 200), ("sup", 404, 404), ("req", 403, 403)],
)
def test_who_reads_and_who_tells(client, team, private, key, read, write):
    login(client, team[key])
    url = f"/projects/{private}/updates"

    assert client.get(url).status_code == read
    assert client.get(f"{url}/new").status_code == write
    posted = client.post(f"{url}/new", data={"salud": "EN_PLAZO", "texto": "Bien."})
    assert posted.status_code == (302 if write == 200 else write)
    # Se ofrece solo a quien puede.
    assert (f'href="{url}/new"' in text(client.get(f"/projects/{private}"))) == (write == 200)


def test_telling_it_from_the_project(client, team, private):
    login(client, team["tec"])
    page = f"/projects/{private}"
    assert "Todavía nadie ha contado cómo va." in plain_text(client.get(page))
    assert "Todavía nadie ha contado cómo va" in plain_text(client.get(f"{page}/updates"))

    empty = client.post(f"{page}/updates/new", data={"salud": "EN_RIESGO", "texto": ""})
    assert "Cuenta en una o dos frases cómo va." in text(empty)
    assert 'value="EN_RIESGO" checked' in text(empty)

    done = client.post(
        f"{page}/updates/new",
        data={"salud": "EN_RIESGO", "texto": "Falta <b>una</b> compra."},
        follow_redirects=True,
    )
    assert "Publicaste cómo va el proyecto." in text(done)

    for found in (done, client.get(f"{page}/updates"), client.get(f"{page}/report")):
        assert "Falta &lt;b&gt;una&lt;/b&gt; compra." in text(found)

    assert "contó cómo va el proyecto" in plain_text(client.get(f"{page}/history"))


def test_the_form_starts_with_what_the_dates_say(client, app, team, private):
    with app.app_context():
        new_task(team, load_project(private), fecha_fin="2026-01-05")

    login(client, team["tec"])
    page = text(client.get(f"/projects/{private}/updates/new"))

    assert 'value="ATRASADO" checked' in page
    assert "Según sus fechas está «Atrasado»: La única tarea sin terminar está vencida." in page


def test_a_finished_project_keeps_its_story_but_offers_nothing(client, app, team, private):
    with app.app_context():
        project = load_project(private)
        publish(team, project, text="Terminamos.")
        change_state(project, ACTIONS["complete"], actor=who(team, "tec"), reason=None)
        db.session.commit()

    login(client, team["tec"])
    page = text(client.get(f"/projects/{private}"))
    assert "Terminamos." in page and "updates/new" not in page
    assert "Según sus fechas" not in page

    for method in (client.get, client.post):
        response = method(f"/projects/{private}/updates/new", follow_redirects=True)
        assert "no admite cambios mientras esté terminado o archivado" in text(response)

    with app.app_context():
        assert db.session.scalar(db.select(db.func.count(ActualizacionEstado.id))) == 1


# --- El recordatorio semanal ------------------------------------------------------------------


def test_a_team_project_is_reminded_once_a_week(ctx):
    project = start(ctx, team_project(ctx, members=("tec",)))
    version, edited = project.version, project.fecha_modificacion

    followed_since(project, MONDAY - timedelta(days=6))
    assert remind() == 0

    followed_since(project, MONDAY - timedelta(days=7))
    assert (remind(), remind(), remind(MONDAY + timedelta(days=4))) == (1, 0, 0)
    # A quien lo gestiona, no a los demás.
    assert (notice_types(ctx, "sup"), notice_types(ctx, "tec")) == (
        ["ESTADO_POR_PUBLICAR"],
        ["PROYECTO_AGREGADO"] if notice_types(ctx, "tec") else [],
    )
    notice = notices(ctx, "sup")[0]
    assert notice.proyecto_id == project.id and "Renovación de equipos" in notice.mensaje

    db.session.expire_all()
    assert (project.version, project.fecha_modificacion) == (version, edited)
    assert remind(MONDAY + timedelta(days=7)) == 1


def test_telling_it_starts_the_week_again(ctx):
    project = start(ctx, team_project(ctx))
    followed_since(project, MONDAY - timedelta(days=30))
    publish(ctx, project, by="sup")

    # Se cuenta desde hoy, que es posterior a ese lunes.
    assert remind() == 0


@pytest.mark.parametrize("slug", ["pause", "complete", "cancel", "archive"])
def test_only_what_is_running_is_reminded(ctx, slug):
    project = start(ctx, team_project(ctx))

    if slug == "archive":
        set_archived(project, True, actor=who(ctx, "sup"))
    else:
        change_state(project, ACTIONS[slug], actor=who(ctx, "sup"), reason="Prueba")

    db.session.commit()
    followed_since(project, MONDAY - timedelta(days=30))
    assert remind() == 0


def test_a_private_project_is_not_reminded_until_it_becomes_a_team_one(ctx):
    project = start(ctx, new_project(ctx, "sup"))
    followed_since(project, MONDAY - timedelta(days=30))
    assert remind() == 0

    update_project(
        project,
        raw(visibilidad="DE_EQUIPO", grupo_id=str(ctx["group_id"])),
        actor=who(ctx, "sup"),
        expected_version=project.version,
    )
    db.session.commit()
    # La semana empieza ese día, no con lo que traía de antes.
    assert project.seguimiento_desde == local_day(current_time())


def test_starting_or_resuming_gives_a_week(ctx):
    project = team_project(ctx)
    today = local_day(current_time())
    assert project.seguimiento_desde is None

    start(ctx, project)
    assert project.seguimiento_desde == today

    change_state(project, ACTIONS["pause"], actor=who(ctx, "sup"), reason=None)
    db.session.commit()
    followed_since(project, date(2026, 1, 1))
    db.session.refresh(project)
    change_state(project, ACTIONS["resume"], actor=who(ctx, "sup"), reason=None)
    assert project.seguimiento_desde == today


def test_nobody_is_reminded_on_a_day_off(ctx):
    project = start(ctx, team_project(ctx))
    followed_since(project, MONDAY - timedelta(days=30))
    saturday = MONDAY - timedelta(days=2)

    assert (remind(saturday), remind(saturday + timedelta(days=1)), remind()) == (0, 0, 1)


def test_a_technician_left_as_lead_is_not_asked_for_what_they_cannot_do(ctx):
    project = start(ctx, team_project(ctx, members=("tec",)))
    db.session.execute(
        db.update(ProyectoMiembro)
        .where(ProyectoMiembro.usuario_id == ctx["tec"]["id"])
        .values(rol="RESPONSABLE")
    )
    followed_since(project, MONDAY - timedelta(days=30))

    assert remind() == 1
    assert "ESTADO_POR_PUBLICAR" in notice_types(ctx, "sup")
    assert "ESTADO_POR_PUBLICAR" not in notice_types(ctx, "tec")


def test_the_module_switched_off_reminds_nobody(app, ctx):
    followed_since(start(ctx, team_project(ctx)), MONDAY - timedelta(days=30))
    app.config["PROJECTS_ENABLED"] = False

    assert remind() == 0


def test_two_schedulers_remind_only_once(app, team):
    with app.app_context():
        project = start(team, team_project(team))
        followed_since(project, MONDAY - timedelta(days=30))

    assert run_in_threads(app, [remind, remind]) == ["ok", "ok"]

    with app.app_context():
        assert notice_types(team, "sup").count("ESTADO_POR_PUBLICAR") == 1


def test_it_decides_with_what_is_saved_and_not_with_what_it_had_read(ctx):
    project = start(ctx, team_project(ctx))
    followed_since(project, MONDAY - timedelta(days=30))
    assert project.estado == ProjectState.EN_CURSO

    with db.engine.begin() as connection:
        connection.execute(
            sql("UPDATE proyectos SET nombre = 'Otro nombre' WHERE id = :id"), {"id": project.id}
        )

    assert [found.nombre for found in claim_status_pending(MONDAY)] == ["Otro nombre"]
    db.session.rollback()


def test_the_scheduler_includes_it_and_a_failure_does_not_stop_the_rest(ctx, monkeypatch):
    followed_since(start(ctx, team_project(ctx)), MONDAY - timedelta(days=30))
    now = datetime(2026, 11, 16, 15, tzinfo=UTC)

    def broken(_day):
        raise RuntimeError("base caída")

    with monkeypatch.context() as patch:
        patch.setattr("src.ticketnode.scheduler.claim_status_pending", broken)
        result = run_once(now)

    assert (result.projects, result.failures) == (0, 1)
    assert run_once(now).projects == 1
