"""Las líneas base de un proyecto (docs/06, RN-207): guardarlas, compararlas y quién puede. Lo que
hace el JavaScript está en `test_browser_gantt_edit.py`."""

import re
import threading

import pytest
from sqlalchemy.exc import IntegrityError

from src.ticketnode.extensions import db
from src.ticketnode.models import LineaBase, LineaBaseTarea, TaskCategory
from src.ticketnode.models.linea_base import MAX_BASELINES, BaselineImmutableError
from src.ticketnode.projects.base import ProjectDataError, ProjectRuleError
from src.ticketnode.projects.baselines import (
    compare,
    latest_for,
    list_baselines,
    save_baseline,
)
from src.ticketnode.projects.service import set_archived
from src.ticketnode.tasks.progress import project_progress
from src.ticketnode.tasks.workdays import Workdays
from tests import group_helpers, project_helpers
from tests.project_helpers import new_project, who
from tests.task_helpers import (
    events,
    load_project,
    milestone_type,
    move,
    new_task,
    update,
)
from tests.test_pages_smoke import QueryCounter
from tests.ticket_helpers import login, plain_text

people = group_helpers.people
team = project_helpers.team


@pytest.fixture()
def project(app, team):
    with app.app_context():
        return new_project(team, "tec", members=("tec2",), fecha_fin="2026-11-30").public_id


def dated(team, project, title, start, end, **changes):
    """Con días de noviembre de 2026: el 2, el 9 y el 16 son lunes."""
    return new_task(team, project, title, **days(start, end), **changes)


def days(start, end) -> dict:
    return {
        name: "" if value is None else f"2026-11-{value:02d}"
        for name, value in (("fecha_inicio", start), ("fecha_fin", end))
    }


def save(team, project, note=None, by="tec"):
    baseline = save_baseline(project, note, actor=who(team, by))
    db.session.commit()

    return baseline


def compared(project, baseline):
    workdays = Workdays()

    return compare(baseline, project_progress(project, workdays).nodes, workdays)


# --- Guardar ---------------------------------------------------------------------------------


def test_it_keeps_the_dates_of_that_day(app, team, project):
    with app.app_context():
        found = load_project(project)
        cables = dated(team, found, "Cablear", 2, 6)
        plain = new_task(team, found, "Pintar")
        baseline = save(team, found, "  Plan   aprobado ")

        update(team, cables, **days(9, 13))

        assert (baseline.numero, baseline.nota, baseline.usuario.username) == (
            1,
            "Plan aprobado",
            who(team, "tec").username,
        )
        assert (baseline.fecha_inicio, str(baseline.fecha_fin)) == (None, "2026-11-30")

        kept = {row.tarea_id: row for row in db.session.scalars(db.select(LineaBaseTarea))}

        assert (str(kept[cables.id].fecha_inicio), str(kept[cables.id].fecha_fin)) == (
            "2026-11-02",
            "2026-11-06",
        )
        assert kept[plain.id].fecha_fin is None


def test_cancelled_tasks_and_other_projects_are_left_out(app, team, project):
    with app.app_context():
        found = load_project(project)
        kept = dated(team, found, "Cablear", 2, 6)
        move(team, dated(team, found, "Descartada", 2, 6), TaskCategory.CANCELADA)
        dated(team, new_project(team, "tec", nombre="Otro"), "De otro", 2, 6)
        save(team, found)

        assert db.session.scalars(db.select(LineaBaseTarea.tarea_id)).all() == [kept.id]


def test_each_project_numbers_its_own(app, team, project):
    with app.app_context():
        found, other = load_project(project), new_project(team, "tec", nombre="Otro")

        for each in (found, other):
            dated(team, each, "Cablear", 2, 6)

        assert [save(team, each).numero for each in (found, found, other)] == [1, 2, 1]
        assert [each.numero for each in list_baselines(found)] == [2, 1]


def test_without_dates_there_is_nothing_to_save(app, team, project):
    with app.app_context():
        found = load_project(project)
        new_task(team, found, "Pintar")

        with pytest.raises(ProjectRuleError, match="Ninguna tarea tiene fechas"):
            save(team, found)

        db.session.rollback()

        assert list_baselines(found) == []


def test_there_is_a_limit(app, team, project):
    with app.app_context():
        found = load_project(project)
        dated(team, found, "Cablear", 2, 6)

        for _ in range(MAX_BASELINES):
            save(team, found)

        with pytest.raises(ProjectRuleError, match="20 líneas base"):
            save(team, found)


def test_a_long_note_is_refused(app, team, project):
    with app.app_context(), pytest.raises(ProjectDataError, match="200 caracteres"):
        save(team, load_project(project), "x" * 201)


def test_it_cannot_be_changed_or_deleted(app, team, project):
    with app.app_context():
        found = load_project(project)
        dated(team, found, "Cablear", 2, 6)
        baseline = save(team, found)
        baseline.nota = "Otra"

        with pytest.raises(BaselineImmutableError):
            db.session.commit()

        db.session.rollback()
        db.session.delete(db.session.scalar(db.select(LineaBaseTarea)))

        with pytest.raises(BaselineImmutableError):
            db.session.commit()

        db.session.rollback()


def test_the_database_refuses_a_task_of_another_project(app, team, project):
    with app.app_context():
        found = load_project(project)
        dated(team, found, "Cablear", 2, 6)
        baseline = save(team, found)
        foreign = dated(team, new_project(team, "tec", nombre="Otro"), "De otro", 2, 6)
        db.session.add(
            LineaBaseTarea(
                linea_base_id=baseline.id, tarea_id=foreign.id, proyecto_id=found.id
            )
        )

        with pytest.raises(IntegrityError):
            db.session.commit()

        db.session.rollback()


def test_two_people_at_once_get_two_numbers(app, team, project):
    with app.app_context():
        dated(team, load_project(project), "Cablear", 2, 6)

    ready = threading.Barrier(2)
    problems = []

    def work():
        with app.app_context():
            try:
                found = load_project(project)
                ready.wait(timeout=10)
                save(team, found)
            except Exception as error:  # noqa: BLE001 - se informa en el hilo principal
                problems.append(error)

    threads = [threading.Thread(target=work) for _ in range(2)]

    for thread in threads:
        thread.start()

    for thread in threads:
        thread.join(timeout=20)

    with app.app_context():
        assert problems == []
        assert sorted(db.session.scalars(db.select(LineaBase.numero))) == [1, 2]


def test_it_is_told_in_the_history(app, team, project):
    with app.app_context():
        found = load_project(project)
        dated(team, found, "Cablear", 2, 6)
        save(team, found, "Plan aprobado")
        told = events(found)[-1]

        assert (told.tipo_evento, told.valor_nuevo) == (
            "LINEA_BASE_GUARDADA",
            {"linea_base": "1", "nota": "Plan aprobado"},
        )


# --- Comparar --------------------------------------------------------------------------------


def test_the_drift_counts_workdays_to_the_end(app, team, project):
    with app.app_context():
        found = load_project(project)
        tasks = {
            "later": dated(team, found, "Después", 2, 6),
            "earlier": dated(team, found, "Antes", 2, 13),
            "same": dated(team, found, "Igual", 2, 6),
            "goal": dated(team, found, "Entrega", None, 6, tipo_id=milestone_type()),
            "begun": dated(team, found, "Solo inicio", 6, None),
            "undated": new_task(team, found, "Pintar"),
            "lost": dated(team, found, "Sin fechas ahora", 2, 6),
            "dropped": dated(team, found, "Cancelada", 2, 6),
        }
        baseline = save(team, found)

        # Del viernes 6 al lunes 9 hay un día laboral; del viernes 13 al jueves 12, uno menos.
        update(team, tasks["later"], **days(2, 9))
        update(team, tasks["earlier"], **days(2, 12))
        # Empezar antes no es una desviación: cuenta el término.
        update(team, tasks["same"], **days(4, 6))
        update(team, tasks["goal"], **days(None, 10))
        update(team, tasks["begun"], **days(9, None))
        update(team, tasks["undated"], **days(2, 3))
        update(team, tasks["lost"], **days(None, None))
        move(team, tasks["dropped"], TaskCategory.CANCELADA)
        added = dated(team, found, "Nueva", 16, 17)
        result = compared(found, baseline)

        assert {name: result.drifts[task.id].days for name, task in tasks.items()} == {
            "later": 1,
            "earlier": -1,
            "same": 0,
            "goal": 2,
            "begun": 1,
            "undated": None,
            "lost": None,
            "dropped": None,
        }
        assert added.id not in result.drifts
        assert (result.later, result.earlier, result.added) == (3, 1, 1)
        assert (str(result.end_before), str(result.end_after)) == ("2026-11-13", "2026-11-17")
        assert (result.end_days, result.end_text) == (2, "2 días después")


def test_what_contains_others_is_not_counted_twice(app, team, project):
    with app.app_context():
        found = load_project(project)
        phase = new_task(team, found, "Fase")
        cables = dated(team, found, "Cablear", 2, 6, parent=phase)
        baseline = save(team, found)
        update(team, cables, **days(2, 10))
        result = compared(found, baseline)

        assert (result.drifts[phase.id].days, result.drifts[cables.id].days) == (2, 2)
        assert result.later == 1


def test_a_task_is_compared_with_the_last_one(app, team, project):
    with app.app_context():
        found = load_project(project)
        cables = dated(team, found, "Cablear", 2, 6)

        assert latest_for(cables, Workdays()) is None

        save(team, found)
        update(team, cables, **days(2, 10))
        save(team, found)
        update(team, cables, **days(2, 11))
        added = dated(team, found, "Nueva", 16, 17)
        told = latest_for(cables, Workdays())

        assert (told.baseline.numero, told.drift.days) == (2, 1)
        assert latest_for(added, Workdays()).drift is None


# --- Pantallas -------------------------------------------------------------------------------


@pytest.fixture()
def drifted(app, team, project):
    """El número de la tarea que se atrasó tres días después de guardar la línea base."""
    with app.app_context():
        found = load_project(project)
        cables = dated(team, found, "Cablear", 2, 6)
        save(team, found, "Plan <b>aprobado</b>")
        update(team, cables, **days(4, 11))
        dated(team, found, "Nueva", 2, 3)

        return cables.public_id


def gantt(project, number=1) -> str:
    return f"/projects/{project}/gantt?linea={number}"


def test_the_gantt_tells_the_drift(client, team, project, drifted):
    login(client, team["tec2"])
    response = client.get(gantt(project))
    page, seen = response.text, plain_text(response)

    assert re.search(
        rf'data-task="{drifted}"[^>]*data-base-start="2026-11-02" data-base-end="2026-11-06"', page
    )
    assert "02-11-2026 a 06-11-2026 3 días después" in seen
    assert "No estaba" in seen
    assert "Comparado con la línea base 1" in seen
    assert "terminaba el 06-11-2026 y ahora termina el 11-11-2026 : 3 días después." in seen
    assert "1 tarea termina después y 1 tarea no estaba." in seen
    assert "Plan &lt;b&gt;aprobado&lt;/b&gt;" in page and "<b>aprobado" not in page


@pytest.mark.parametrize("asked", ["", "?linea=9", "?linea=x", "?linea=99999999999999999999"])
def test_without_a_known_baseline_nothing_is_compared(client, team, project, drifted, asked):
    login(client, team["tec"])
    response = client.get(f"/projects/{project}/gantt{asked}")

    assert response.status_code == 200
    assert "data-base-start" not in response.text
    assert "data-baseline-note" not in response.text


def test_the_filters_keep_the_baseline_and_its_numbers(client, team, project, drifted):
    login(client, team["tec"])
    response = client.get(gantt(project) + "&q=Nueva")
    page = response.text

    assert '<input type="hidden" name="linea" value="1">' in page
    assert f'data-task="{drifted}"' not in page
    # La comparación es del proyecto entero.
    assert "1 tarea termina después" in plain_text(response)


def test_the_task_tells_it_too(client, team, project, drifted):
    login(client, team["tec"])
    seen = plain_text(client.get(f"/tasks/{drifted}"))

    assert "Línea base 1 02-11-2026 a 06-11-2026 3 días después" in seen


def test_saving_from_the_gantt_goes_back_comparing(client, app, team, project, drifted):
    login(client, team["tec"])
    back = f"/projects/{project}/gantt?q=Cab&linea=1"
    page = client.get(f"/projects/{project}/baselines/new", query_string={"volver": back})

    assert "Guardar línea base" in page.text

    response = client.post(
        f"/projects/{project}/baselines/new", query_string={"volver": back}, data={"nota": "Dos"}
    )

    assert response.location == f"/projects/{project}/gantt?q=Cab&linea=2"
    assert "Línea base 2 guardada." in client.get(response.location).text


def test_a_long_note_comes_back_with_its_problem(client, team, project, drifted):
    login(client, team["tec"])
    page = client.post(f"/projects/{project}/baselines/new", data={"nota": "x" * 201})

    assert page.status_code == 200
    assert "Máximo 200 caracteres." in page.text


@pytest.mark.parametrize("path", ["baselines/new", "reschedule"])
def test_only_who_manages_it_can(client, app, team, project, drifted, path):
    login(client, team["tec2"])

    for send in (client.get, client.post):
        assert send(f"/projects/{project}/{path}").status_code == 403

    page = client.get(gantt(project)).text

    assert "Línea base 1" in page
    assert "Guardar línea base" not in page


@pytest.mark.parametrize("path", ["baselines/new", "reschedule"])
def test_who_does_not_see_the_project_gets_a_404(client, team, project, path):
    login(client, team["sup2"])

    assert client.post(f"/projects/{project}/{path}").status_code == 404


def test_a_read_only_project_keeps_them_but_takes_no_more(client, app, team, project, drifted):
    with app.app_context():
        set_archived(load_project(project), True, actor=who(team, "tec"))
        db.session.commit()

    login(client, team["tec"])
    page = client.get(gantt(project)).text

    assert "3 días después" in page
    assert "Guardar línea base" not in page

    client.post(f"/projects/{project}/baselines/new")

    with app.app_context():
        assert len(list_baselines(load_project(project))) == 1


def test_a_saved_view_remembers_it(client, app, team, project, drifted):
    login(client, team["tec"])
    response = client.post(
        f"/projects/{project}/views/new",
        query_string={"volver": gantt(project)},
        data={"nombre": "Contra el plan"},
    )

    assert "linea=1" in response.location


def test_comparing_costs_the_same_with_more_tasks(client, app, team, project, drifted):
    login(client, team["tec"])

    def cost():
        with app.app_context(), QueryCounter() as counter:
            assert client.get(gantt(project)).status_code == 200

        return counter.count

    cost()
    before = cost()

    with app.app_context():
        for number in range(12):
            dated(team, load_project(project), f"Otra {number}", 2, 6)

    assert cost() == before
