"""Las pantallas de las reglas y de las tareas que se repiten: quién entra, qué ve y qué puede hacer
(EVO-57; docs/06, RN-250 a RN-257; docs/11, 41.1 quaterdecies)."""

import re

import pytest

from src.ticketnode.extensions import db
from src.ticketnode.models import Automatizacion, NotificationEvent, TareaRecurrente
from src.ticketnode.notifications.events import notify_rule
from src.ticketnode.projects.service import ACTIONS, change_state
from src.ticketnode.security import can_edit_recurring
from src.ticketnode.tasks.recurring import create_due
from tests import group_helpers, project_helpers
from tests.automation_helpers import new_recurring, new_rule, runs, weekly
from tests.project_helpers import new_project, team_project, who
from tests.task_helpers import (
    assignees,
    load_project,
    load_task,
    new_label,
    new_task,
    notices,
    state_of,
)
from tests.test_pages_smoke import QueryCounter
from tests.ticket_helpers import login, plain_text, text

people = group_helpers.people
team = project_helpers.team


@pytest.fixture()
def private(app, team):
    """El proyecto privado de Diego (`tec`), con Valentina (`tec2`) como Miembro."""
    with app.app_context():
        return new_project(team, "tec", members=("tec2",)).public_id


@pytest.fixture()
def rule(app, team, private):
    with app.app_context():
        return new_rule(team, load_project(private), "Avisar lo hecho").id


@pytest.fixture()
def item(app, team, private):
    """Una tarea que se repite y que programó Valentina, que es solo Miembro."""
    with app.app_context():
        project = load_project(private)
        label = new_label(team, project, "Respaldos")

        return new_recurring(team, project, by="tec2", to=("tec2",), labels=[label.id]).id


def rule_data(**changes) -> dict:
    return {
        "nombre": "Avisar",
        "evento": "CATEGORIA:HECHA",
        "accion_aviso": "GESTION",
        **changes,
    }


def form_data(html: str) -> dict:
    """Lo que enviaría el navegador al guardar el formulario sin tocar nada."""
    form = html[html.index('<form class="card form-card"') :]
    form = form[: form.index("</form>")]
    data: dict[str, list[str]] = {}

    for tag in re.findall(r"<input[^>]*>", form):
        name = re.search(r'name="([^"]*)"', tag)
        value = re.search(r'value="([^"]*)"', tag)

        if name and not ('type="checkbox"' in tag and " checked" not in tag):
            data.setdefault(name[1], []).append(value[1] if value else "")

    for name, options in re.findall(r'<select[^>]*?name="([^"]*)".*?>(.*?)</select>', form, re.DOTALL):
        chosen = re.search(r'value="([^"]*)"[^>]*selected', options)
        data[name] = [chosen[1] if chosen else ""]

    for name, value in re.findall(r'<textarea[^>]*?name="([^"]*)"[^>]*>(.*?)</textarea>', form, re.DOTALL):
        data[name] = [value.strip()]

    return data


# --- Quién ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("key", "read", "define", "plan", "change"),
    [
        ("tec", 200, 200, 200, 200),
        ("admin", 200, 200, 200, 200),
        ("tec2", 200, 403, 200, 200),
        ("sup", 404, 404, 404, 404),
        ("req", 403, 403, 403, 403),
    ],
)
def test_the_routes_ask_for_it(client, team, private, rule, item, key, read, define, plan, change):
    login(client, team[key])
    base = f"/projects/{private}"

    assert client.get(f"{base}/automation").status_code == read
    assert client.get(f"{base}/rules/{rule}").status_code == read

    for path in ("/rules/new", f"/rules/{rule}/edit", f"/rules/{rule}/remove"):
        assert client.get(base + path).status_code == define, path

    assert client.get(f"{base}/recurring/new").status_code == plan

    for path in (f"/recurring/{item}/edit", f"/recurring/{item}/remove"):
        assert client.get(base + path).status_code == change, path

    done = {200: 302}
    switched = client.post(f"{base}/rules/{rule}/switch", data={"valor": "no"})
    assert switched.status_code == done.get(define, define)
    paused = client.post(f"{base}/recurring/{item}/switch", data={"valor": "no"})
    assert paused.status_code == done.get(change, change)


def test_who_may_change_each_one(app, team):
    """Quien gestiona, todas; quien participa, las que programó."""
    with app.app_context():
        project = team_project(team, members=("tec", "tec2"))
        own = new_recurring(team, project, by="tec")
        expected = {"admin": True, "sup": True, "tec": True, "tec2": False, "sup2": False}
        assert {key: can_edit_recurring(who(team, key), own) for key in expected} == expected


def test_a_member_sees_the_rules_but_not_their_buttons(client, team, private, rule, item):
    login(client, team["tec2"])
    page = text(client.get(f"/projects/{private}/automation"))
    assert "Avisar lo hecho" in page and "rules/new" not in page
    assert f"/recurring/{item}/edit" in page

    page = text(client.get(f"/projects/{private}/rules/{rule}"))
    assert "/switch" not in page and "/remove" not in page


def test_what_is_from_another_project_does_not_exist(client, app, team, private, rule, item):
    with app.app_context():
        other = new_project(team, "tec", nombre="Otro").public_id

    login(client, team["tec"])

    for path in (f"/rules/{rule}", f"/rules/{rule}/edit", f"/recurring/{item}/edit"):
        assert client.get(f"/projects/{other}{path}").status_code == 404
        assert client.get(f"/projects/{private}{path}").status_code == 200


def test_a_finished_project_is_only_read(client, app, team, private, rule, item):
    with app.app_context():
        for slug in ("start", "complete"):
            change_state(load_project(private), ACTIONS[slug], actor=who(team, "tec"), reason=None)

        db.session.commit()

    login(client, team["tec"])
    base = f"/projects/{private}"
    page = text(client.get(f"{base}/automation"))
    assert "/edit" not in page.split('id="se-repiten"')[1]
    assert "Qué haría ahora" not in text(client.get(f"{base}/rules/{rule}"))

    for path in ("/rules/new", f"/rules/{rule}/edit", "/recurring/new", f"/recurring/{item}/edit"):
        assert client.get(base + path).status_code == 302


# --- Las reglas -------------------------------------------------------------------------------


def test_from_creating_it_to_removing_it(client, app, team, private):
    login(client, team["tec"])
    base = f"/projects/{private}"
    page = plain_text(client.post(f"{base}/rules/new", data=rule_data(), follow_redirects=True))
    assert "quedó creada y apagada" in page and "Qué haría ahora" in page

    with app.app_context():
        rule = db.session.scalar(db.select(Automatizacion.id))

    client.post(f"{base}/rules/{rule}/switch", data={"valor": "si"})
    page = plain_text(client.get(f"{base}/automation"))
    assert "Encendida" in page and "Una tarea pasa a «Hecha»" in page

    client.post(f"{base}/rules/{rule}/remove")
    page = plain_text(client.get(f"{base}/automation"))
    assert "La regla «Avisar» se quitó." in page and "Todavía no hay reglas" in page
    assert client.get(f"{base}/rules/{rule}").status_code == 404


def test_what_is_wrong_goes_next_to_its_field(client, team, private):
    login(client, team["tec"])
    page = client.post(
        f"/projects/{private}/rules/new", data=rule_data(nombre="", accion_aviso="")
    )
    assert page.status_code == 200
    html = text(page)
    assert 'id="nombre-error"' in html and 'id="accion_estado-error"' in html


def test_saving_the_forms_untouched_changes_nothing(client, app, team, private, rule, item):
    login(client, team["tec"])

    for path in (f"/rules/{rule}/edit", f"/recurring/{item}/edit"):
        url = f"/projects/{private}{path}"
        page = client.post(url, data=form_data(text(client.get(url))), follow_redirects=True)
        assert "No había cambios que guardar." in plain_text(page), path

    with app.app_context():
        saved = db.session.get(TareaRecurrente, item)
        assert [user.username for user in saved.responsables] == ["tec2"]
        assert [label.nombre for label in saved.etiquetas] == ["Respaldos"]


def test_a_late_change_is_not_saved(client, app, team, private, rule):
    login(client, team["tec"])
    url = f"/projects/{private}/rules/{rule}/edit"
    late = rule_data(nombre="Tarde", version="1")
    page = client.post(url, data=late, follow_redirects=True)
    assert "Otra persona cambió esta regla" in plain_text(page)

    with app.app_context():
        assert db.session.get(Automatizacion, rule).nombre == "Avisar lo hecho"


def test_the_person_is_told_what_the_rule_did(client, app, team, private, rule):
    """Y nada si el cambio no llegó a guardarse."""
    with app.app_context():
        project = load_project(private)
        numbers = [new_task(team, project, f"Tarea {n}", by="tec2").public_id for n in range(5)]
        done = state_of(project, "HECHA")
        versions = {str(n): load_task(n).version for n in numbers}

    login(client, team["tec2"])
    response = client.post(
        f"/tasks/{numbers[0]}/fields/status", data={"valor": str(done)}, follow_redirects=True
    )
    page = plain_text(response)
    assert f"La regla «Avisar lo hecho» actuó en T-{numbers[0]}: avisó a Diego Soto." in page

    client.post(
        f"/projects/{private}/tasks/bulk/status",
        data={"valor": str(done), "tarea": [f"{n}-{versions[str(n)]}" for n in numbers[1:]]},
    )

    page = plain_text(client.get(f"/projects/{private}"))
    assert "Las reglas del proyecto actuaron 4 veces en 4 tareas." in page

    with app.app_context():
        assert len(runs()) == 5

    assert "actuó en" not in plain_text(client.get(f"/projects/{private}"))


def test_the_notice_opens_the_task_or_the_project(client, app, team, private, rule):
    with app.app_context():
        project = load_project(private)
        tasks = [new_task(team, project, f"Tarea {n}") for n in range(2)]
        notify_rule("Avisar lo hecho", "pasó a «Hecha»", tasks[:1], who(team, "tec"))
        notify_rule("Avisar lo hecho", "pasó a «Hecha»", tasks, who(team, "tec"))
        db.session.commit()
        first, second = notices(team, "tec")
        assert first.tipo_evento == second.tipo_evento == NotificationEvent.AVISO_DE_REGLA
        ids, number = (first.id, second.id), tasks[0].public_id

    login(client, team["tec"])
    where = [client.post(f"/notifications/{i}/open").headers["Location"] for i in ids]
    assert where[0].endswith(f"/tasks/{number}")
    assert where[1].endswith(f"/projects/{private}/list")


# --- Las tareas que se repiten ----------------------------------------------------------------


def test_from_programming_it_to_the_task(client, app, team, private):
    login(client, team["tec2"])
    base = f"/projects/{private}"
    data = weekly(responsables=str(team["tec"]["id"]), fecha_inicio="2026-01-05")
    page = plain_text(client.post(f"{base}/recurring/new", data=data, follow_redirects=True))
    assert "«Revisar los respaldos» quedó programada." in page and "Cada lunes" in page

    with app.app_context():
        item = db.session.scalar(db.select(TareaRecurrente))
        task = create_due(item.id, item.proxima_fecha)
        db.session.commit()
        number, item_id = task.public_id, item.id
        assert assignees(task) == ["tec1"]

    page = plain_text(client.get(f"/tasks/{number}"))
    assert "Se repite Cada lunes" in page and "Creada por Sistema" in page

    page = client.post(f"{base}/recurring/{item_id}/switch", data={"valor": "no"}, follow_redirects=True)
    assert "En pausa" in plain_text(page)
    client.post(f"{base}/recurring/{item_id}/remove")
    page = plain_text(client.get(f"{base}/automation"))
    assert "Ninguna tarea se repite" in page
    # La que ya creó sigue ahí.
    assert client.get(f"/tasks/{number}").status_code == 200


def test_the_errors_keep_what_was_written(client, team, private):
    login(client, team["tec"])
    data = weekly(titulo="Con espacio", dias_semana=[], cada="99")
    html = text(client.post(f"/projects/{private}/recurring/new", data=data))
    assert 'value="Con espacio"' in html and 'value="99"' in html
    assert 'id="dias_semana-error"' in html and 'id="cada-error"' in html


# --- El costo ---------------------------------------------------------------------------------


def test_the_page_always_costs_the_same(client, app, team, private, rule, item):
    login(client, team["tec"])

    def count(path) -> int:
        client.get(path)

        with app.app_context(), QueryCounter() as counter:
            assert client.get(path).status_code == 200

        return counter.count

    paths = (f"/projects/{private}/automation", f"/projects/{private}/rules/{rule}")

    with app.app_context():
        new_task(team, load_project(private), to=("tec",))

    before = [count(path) for path in paths]

    with app.app_context():
        project = load_project(private)

        for number in range(4):
            label = new_label(team, project, f"Etiqueta {number}")
            new_rule(team, project, f"Regla {number}", accion_etiqueta=str(label.id))
            new_recurring(team, project, to=("tec", "tec2"), labels=[label.id])
            new_task(team, project, f"Tarea {number}", to=("tec2",), label_ids=[label.id])

    assert [count(path) for path in paths] == before


def test_a_strange_page_does_not_break_it(client, team, private, rule):
    login(client, team["tec"])

    for query in ("?page=99", "?page=x", "?page=-1"):
        assert client.get(f"/projects/{private}/rules/{rule}{query}").status_code == 200

    assert client.get(f"/projects/{private}/rules/99999999999999999999").status_code == 404
