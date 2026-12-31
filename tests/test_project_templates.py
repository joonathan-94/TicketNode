"""Las plantillas de proyecto (docs/06, RN-209): qué guardan, crear un proyecto con una y quién
puede cambiarlas. Cómo se ven está en `test_browser_templates.py`."""

import json
import re
from copy import deepcopy
from datetime import date

import pytest
from sqlalchemy.exc import IntegrityError

from src.ticketnode.extensions import db
from src.ticketnode.models import (
    FieldType,
    Notificacion,
    PlantillaProyecto,
    Prioridad,
    Proyecto,
    Tarea,
    TareaDependencia,
    TaskCategory,
    TipoTarea,
)
from src.ticketnode.projects import template_content
from src.ticketnode.projects.base import ProjectDataError, ProjectRuleError
from src.ticketnode.projects.service import ACTIONS, change_state
from src.ticketnode.projects.service import set_archived as archive_project
from src.ticketnode.projects.states import update_state
from src.ticketnode.projects.template_content import (
    BrokenTemplateError,
    Content,
    content_of_project,
    parse,
)
from src.ticketnode.projects.template_use import create_from_template
from src.ticketnode.projects.template_view import view_of
from src.ticketnode.projects.templates import (
    TemplateNameTakenError,
    save_as_template,
    set_archived,
    update_template,
)
from src.ticketnode.tasks.dependencies import problem_of
from src.ticketnode.tasks.dependency_changes import add_dependency
from src.ticketnode.tasks.service import add_step
from src.ticketnode.tasks.workdays import Workdays
from tests import group_helpers, project_helpers
from tests.project_helpers import join, new_project, team_project, who
from tests.task_helpers import (
    events,
    load_project,
    milestone_type,
    move,
    new_field,
    new_label,
    new_task,
)
from tests.test_pages_smoke import QueryCounter
from tests.ticket_helpers import audit_entries, login, plain_text

people = group_helpers.people
team = project_helpers.team


def dated(start, end) -> dict:
    """Días de noviembre de 2026: el 2, el 9, el 16 y el 23 son lunes."""
    return {
        name: "" if value is None else f"2026-11-{value:02d}"
        for name, value in (("fecha_inicio", start), ("fecha_fin", end))
    }


@pytest.fixture()
def source(app, team):
    """Un proyecto de equipo con de todo: es lo que se guarda en casi todas las pruebas."""
    with app.app_context():
        project = team_project(
            team, "sup", members=("tec",), nombre="Cambio de sede", **dated(2, 30)
        )
        urgent = new_label(team, project, "Urgente", "orange", by="sup")
        new_field(team, project, "Proveedor", by="sup")
        new_field(team, project, "Sede", FieldType.LISTA, "Norte\nSur", by="sup")
        phase = new_task(team, project, "Preparar", by="sup")
        plan = new_task(
            team, project, "Hacer el plano", by="sup", to=("tec",), parent=phase,
            label_ids=[urgent.id], descripcion="Con medidas", estimacion="2,5", **dated(2, 4),
        )
        add_step(plan, "Medir la sala", actor=who(team, "sup"))
        # De viernes a martes: tres días laborales.
        move_it = new_task(team, project, "Trasladar", by="sup", parent=phase, **dated(6, 10))
        ready = new_task(team, project, "Listo", by="sup", tipo_id=milestone_type(), **dated(None, 12))
        new_task(team, project, "Ordenar los cables", by="sup")
        add_dependency(move_it, plan, "FI", "1", actor=who(team, "sup"))
        add_dependency(ready, move_it, "FI", "0", actor=who(team, "sup"))
        db.session.commit()

        return project.public_id


def save(team, number, name="Mudanza", by="sup", replace_id=None, description=None):
    template = save_as_template(
        load_project(number),
        {"nombre": name, "descripcion": description},
        actor=who(team, by),
        replace_id=replace_id,
    )
    db.session.commit()

    return template


def use(team, template, start="2027-03-01", by="tec", members=(), **changes) -> Proyecto:
    project = create_from_template(
        template,
        {"nombre": "Otra mudanza", "fecha_inicio": start, **changes},
        actor=who(team, by),
        member_ids=[team[key]["id"] for key in members],
    )
    db.session.commit()

    return project


def tasks_of(project) -> dict[str, Tarea]:
    return {
        task.titulo: task
        for task in db.session.scalars(db.select(Tarea).where(Tarea.proyecto_id == project.id))
    }


# --- Qué se guarda ----------------------------------------------------------------------------


def test_a_template_keeps_the_structure(app, team, source):
    with app.app_context():
        content = parse(save(team, source).estructura)

        assert [s.nombre for s in content.estados][:3] == ["Pendiente", "Por hacer", "En curso"]
        assert [(label.nombre, label.tono) for label in content.etiquetas] == [("Urgente", "orange")]
        assert [(f.nombre, f.tipo, f.opciones) for f in content.campos] == [
            ("Proveedor", "TEXTO", []),
            ("Sede", "LISTA", ["Norte", "Sur"]),
        ]
        assert [(t.titulo, t.dentro_de, t.inicio, t.fin) for t in content.tareas] == [
            # Las fechas de una fase salen de sus tareas: no se guardan.
            ("Preparar", None, None, None),
            ("Hacer el plano", 0, 0, 2),
            ("Trasladar", 0, 4, 6),
            ("Listo", None, None, 8),
            ("Ordenar los cables", None, None, None),
        ]
        assert [(d.antes, d.despues, d.tipo, d.dias_espera) for d in content.dependencias] == [
            (1, 2, "FI", 1),
            (2, 3, "FI", 0),
        ]
        plan = content.tareas[1]
        assert (plan.descripcion, plan.estimacion, plan.etiquetas, plan.pasos) == (
            "Con medidas", "2,5", [0], ["Medir la sala"],
        )


def test_a_template_never_keeps_people_dates_or_progress(app, team, source):
    with app.app_context():
        stored = json.dumps(save(team, source).estructura)

        assert not re.search(r"\d{4}-\d{2}-\d{2}", stored)
        assert "tec1" not in stored and "Soto" not in stored
        assert set(json.loads(stored)["tareas"][0]) == {
            "titulo", "descripcion", "tipo_id", "prioridad_id", "estimacion", "etiquetas",
            "pasos", "dentro_de", "inicio", "fin",
        }


def test_cancelled_tasks_and_archived_labels_stay_out(app, team, source):
    with app.app_context():
        project = load_project(source)
        move(team, tasks_of(project)["Trasladar"], TaskCategory.CANCELADA, by="sup")
        content = parse(save(team, source).estructura)

        assert "Trasladar" not in [task.titulo for task in content.tareas]
        assert content.dependencias == []


def test_days_count_from_the_first_task_if_it_is_before_the_project(app, team):
    with app.app_context():
        project = new_project(team, "sup", **dated(9, None))
        new_task(team, project, "Antes de empezar", by="sup", **dated(5, 6))
        new_task(team, project, "En fin de semana", by="sup", **dated(14, 15))
        content = content_of_project(project)

        assert [(t.inicio, t.fin) for t in content.tareas] == [(0, 1), (7, 7)]


def test_a_gap_before_the_first_task_is_kept(app, team):
    with app.app_context():
        project = new_project(team, "sup", **dated(2, None))
        new_task(team, project, "Más tarde", by="sup", **dated(9, 9))

        assert content_of_project(project).tareas[0].inicio == 5


def test_a_project_with_too_many_tasks_is_rejected(app, team, monkeypatch, source):
    monkeypatch.setattr(template_content, "MAX_TEMPLATE_TASKS", 4)

    with app.app_context(), pytest.raises(ProjectRuleError, match="admite hasta 4 tareas y este proyecto tiene 5"):
        save(team, source)


def test_a_finished_project_can_be_saved(app, team, source):
    with app.app_context():
        project = load_project(source)
        change_state(project, ACTIONS["start"], actor=who(team, "sup"))
        change_state(project, ACTIONS["complete"], actor=who(team, "sup"))
        archive_project(project, True, actor=who(team, "sup"))
        db.session.commit()

        assert save(team, source).id


# --- El nombre --------------------------------------------------------------------------------


def test_a_taken_name_is_replaced_only_if_the_person_agrees(app, team, source):
    with app.app_context():
        first = save(team, source, "Mudanza", description="La de siempre")
        other = save(team, source, "Traslado")
        new_task(team, load_project(source), "Una más", by="sup")

        with pytest.raises(TemplateNameTakenError) as error:
            save(team, source, " mudanza ")

        assert error.value.template.id == first.id

        # Aceptó reemplazar otra y después cambió el nombre: no vale para esta.
        with pytest.raises(TemplateNameTakenError):
            save(team, source, "mudanza", replace_id=other.id)

        db.session.rollback()
        replaced = save(team, source, "MUDANZA", replace_id=first.id)

        assert (replaced.id, replaced.nombre, replaced.version) == (first.id, "MUDANZA", 2)
        assert replaced.descripcion == "La de siempre"
        assert "Una más" in [t["titulo"] for t in replaced.estructura["tareas"]]
        assert db.session.scalar(db.select(db.func.count(PlantillaProyecto.id))) == 2


@pytest.mark.parametrize(
    ("raw", "field"),
    [
        ({"nombre": "  "}, "nombre"),
        ({"nombre": "a" * 101}, "nombre"),
        ({"nombre": "Bien", "descripcion": "a" * 301}, "descripcion"),
    ],
)
def test_the_texts_are_checked(app, team, source, raw, field):
    with app.app_context(), pytest.raises(ProjectDataError) as error:
        save_as_template(load_project(source), raw, actor=who(team, "sup"))

    assert set(error.value.problems) == {field}


def test_the_database_rejects_two_with_the_same_name(app, team, source):
    with app.app_context():
        template = save(team, source)
        db.session.add(
            PlantillaProyecto(
                nombre="MUDANZA", metodologia="KANBAN", estructura={}, usuario_creacion_id=template.usuario_creacion_id
            )
        )

        with pytest.raises(IntegrityError, match="uq_plantillas_proyecto_nombre_lower"):
            db.session.commit()


# --- Usarla -----------------------------------------------------------------------------------


def test_the_project_gets_the_structure_with_its_own_dates(app, team, source):
    with app.app_context():
        project = use(team, save(team, source), "2027-03-05", members=("tec2",))
        tasks = tasks_of(project)

        # El 5 es viernes: el tercer día es el martes 9.
        assert {title: (t.fecha_inicio, t.fecha_fin) for title, t in tasks.items()} == {
            "Preparar": (date(2027, 3, 5), date(2027, 3, 15)),
            "Hacer el plano": (date(2027, 3, 5), date(2027, 3, 9)),
            "Trasladar": (date(2027, 3, 11), date(2027, 3, 15)),
            "Listo": (None, date(2027, 3, 17)),
            "Ordenar los cables": (None, None),
        }
        assert (project.fecha_inicio, project.fecha_fin) == (date(2027, 3, 5), date(2027, 3, 17))
        assert (project.metodologia, project.visibilidad) == ("CLASICO", "PRIVADO")
        assert tasks["Trasladar"].padre is tasks["Preparar"]
        assert tasks["Listo"].es_hito
        assert all(not t.responsables_vigentes and t.avance == 0 for t in tasks.values())
        assert all(t.estado.nombre == "Por hacer" for t in tasks.values())
        assert [e.nombre for e in tasks["Hacer el plano"].etiquetas] == ["Urgente"]
        assert [(p.texto, p.hecho) for p in tasks["Hacer el plano"].pasos] == [("Medir la sala", False)]
        assert [o.nombre for o in project.campos[1].opciones] == ["Norte", "Sur"]


def test_saving_the_new_project_gives_the_same_template(app, team, source):
    """Ida y vuelta: si algo se perdiera al guardar o al usar, no serían iguales."""
    with app.app_context():
        template = save(team, source)
        copy = use(team, template, "2027-09-13", by="sup")

        assert content_of_project(copy).dump() == template.estructura


def test_starting_on_a_day_off_moves_the_tasks_and_not_the_project(app, team, source):
    with app.app_context():
        project = use(team, save(team, source), "2027-03-06")  # sábado

        assert project.fecha_inicio == date(2027, 3, 6)
        assert tasks_of(project)["Hacer el plano"].fecha_inicio == date(2027, 3, 8)


def test_changing_the_template_does_not_touch_its_projects(app, team, source):
    with app.app_context():
        template = save(team, source)
        project = use(team, template)
        before = content_of_project(project)
        new_task(team, load_project(source), "Una más", by="sup")
        save(team, source, replace_id=template.id)
        set_archived(template, True, actor=who(team, "sup"))
        db.session.commit()

        assert content_of_project(project) == before


def test_every_task_has_its_history_and_nobody_is_notified(app, team, source):
    with app.app_context():
        project = use(team, save(team, source), members=("tec2",))
        found = events(project)

        assert [e.tipo_evento for e in found] == ["TAREA_CREADA"] * 5
        moved = next(e for e in found if e.tarea.titulo == "Trasladar")
        assert moved.valor_nuevo["dentro_de"].endswith("Preparar")
        assert moved.valor_nuevo["dependencia"][0].endswith("Hacer el plano, 1 día después")
        assert db.session.scalar(db.select(db.func.count(Notificacion.id)).where(Notificacion.usuario_id == team["tec2"]["id"])) == 0
        created = audit_entries()[-1]
        assert (created.accion, created.valor_nuevo["plantilla"]) == ("PROYECTO_CREADO", "Mudanza")


def test_what_was_deactivated_is_not_used(app, team, source):
    with app.app_context():
        project = load_project(source)
        high = db.session.scalar(db.select(Prioridad).where(Prioridad.codigo == "ALTA"))
        phase = db.session.scalar(db.select(TipoTarea).where(TipoTarea.codigo == "ENTREGABLE"))
        new_task(team, project, "Con todo", by="sup", tipo_id=str(phase.id), prioridad_id=str(high.id))
        template = save(team, source)
        high.activo = phase.activo = False
        db.session.commit()
        task = tasks_of(use(team, template))["Con todo"]

        assert (task.tipo_id, task.prioridad_id) == (None, None)


def test_the_states_of_the_template_are_used(app, team, source):
    with app.app_context():
        project = load_project(source)
        state = next(s for s in project.estados_tarea if s.nombre == "En curso")
        update_state(
            project, state, {"nombre": "Trabajando", "tono": "orange", "limite_en_curso": 4}, actor=who(team, "sup")
        )
        db.session.commit()
        copy = use(team, save(team, source))

        assert ("Trabajando", "orange", 4) in [
            (s.nombre, s.tono, s.limite_en_curso) for s in copy.estados_tarea
        ]


def test_the_cost_does_not_grow_with_every_task(app, team, source):
    def cost(extra) -> int:
        project = load_project(source)

        for number in range(extra):
            new_task(team, project, f"Tarea {extra}-{number}", by="sup", **dated(2, 3))

        template = save(team, source, f"Con {extra} más")

        with QueryCounter() as counter:
            use(team, template)

        return counter.count

    with app.app_context():
        assert cost(20) <= cost(0) + 3


# --- Una plantilla dañada ---------------------------------------------------------------------


def _set(path, value):
    def change(stored):
        *parents, last = path

        for key in parents:
            stored = stored[key]

        stored[last] = value

    return change


@pytest.mark.parametrize(
    "damage",
    [
        lambda s: s.pop("tareas"),
        lambda s: s["tareas"][0].pop("titulo"),
        _set(("tareas", 0, "responsables"), [1]),
        _set(("estados",), []),
        _set(("estados", 0, "categoria"), "OTRA"),
        _set(("etiquetas", 0, "tono"), "rojizo"),
        _set(("campos", 0, "tipo"), "FORMULA"),
        # Dentro de una que viene después, de sí misma o de una que no existe.
        _set(("tareas", 1, "dentro_de"), 2),
        _set(("tareas", 1, "dentro_de"), 1),
        _set(("tareas", 1, "dentro_de"), -1),
        _set(("tareas", 1, "etiquetas"), [1]),
        _set(("tareas", 1, "inicio"), 5),
        _set(("tareas", 1, "fin"), 30_000),
        _set(("tareas", 1, "inicio"), -1),
        _set(("dependencias", 0, "tipo"), "XX"),
        _set(("dependencias", 0, "antes"), 9),
        # Una con subtareas, dos veces la misma y en círculo.
        _set(("dependencias", 0, "antes"), 0),
        lambda s: s["dependencias"].append(s["dependencias"][0]),
        lambda s: s["dependencias"].append({"antes": 3, "despues": 1, "tipo": "FI", "dias_espera": 0}),
    ],
)
def test_a_damaged_template_is_rejected(app, team, source, damage):
    with app.app_context():
        stored = deepcopy(save(team, source).estructura)
        parse(stored)
        damage(stored)

        with pytest.raises(BrokenTemplateError):
            parse(stored)


def test_four_levels_are_rejected():
    tasks = [
        {"titulo": f"Nivel {level}", "dentro_de": level - 1 if level else None} for level in range(4)
    ]
    stored = Content([]).dump() | {
        "estados": [
            {"nombre": c, "categoria": c, "tono": "blue"} for c in ("POR_HACER", "HECHA", "CANCELADA")
        ]
    }

    assert parse(stored | {"tareas": tasks[:3]}).levels() == [1, 2, 3]

    with pytest.raises(BrokenTemplateError):
        parse(stored | {"tareas": tasks})


# --- Cambiarla y archivarla -------------------------------------------------------------------


def test_editing_and_archiving_leave_their_record(app, team, source):
    with app.app_context():
        template = save(team, source)
        sup = who(team, "sup")
        assert update_template(template, {"nombre": "Traslado"}, actor=sup, expected_version=1)
        assert not update_template(template, {"nombre": "Traslado"}, actor=sup, expected_version=2)

        with pytest.raises(ProjectRuleError, match="Otra persona cambió"):
            update_template(template, {"nombre": "Otro"}, actor=sup, expected_version=1)

        assert set_archived(template, True, actor=sup)
        assert not set_archived(template, True, actor=sup)
        other = save(team, source, "Traslado")

        with pytest.raises(ProjectRuleError, match="ya hay otra plantilla llamada «Traslado»"):
            set_archived(template, False, actor=sup)

        set_archived(other, True, actor=sup)
        set_archived(template, False, actor=sup)
        db.session.commit()

        assert [e.accion for e in audit_entries() if e.entidad_tipo == "plantilla_proyecto"] == [
            "PLANTILLA_CREADA", "PLANTILLA_MODIFICADA", "PLANTILLA_ARCHIVADA", "PLANTILLA_CREADA",
            "PLANTILLA_ARCHIVADA", "PLANTILLA_RESTAURADA",
        ]


# --- Las pantallas ----------------------------------------------------------------------------


@pytest.fixture()
def template(app, team, source) -> int:
    with app.app_context():
        return save(team, source, description="Para cambiar de oficina").id


def test_the_gallery_shows_each_template_with_its_figures(client, team, template):
    login(client, team["tec"])
    page = plain_text(client.get("/projects/templates"))

    assert "Mudanza Para cambiar de oficina Clásico 4 tareas 1 hito 9 días laborales" in page
    assert "Archivadas" not in page
    assert "No hay plantillas para esta forma de trabajo" in plain_text(
        client.get("/projects/templates?metodologia=KANBAN")
    )
    assert "Mudanza" in plain_text(client.get("/projects/templates?metodologia=OTRA&page=abc"))


def test_the_detail_says_when_each_task_happens_and_what_it_waits_for(client, team, template):
    login(client, team["tec"])
    page = plain_text(client.get(f"/projects/templates/{template}"))

    assert "Preparar Días 1 a 7" in page
    assert "Listo (hito) Día 9 Empieza cuando termina «Trasladar»" in page
    assert "Empieza cuando termina «Hacer el plano», 1 día después" in page
    assert "Ordenar los cables Sin fechas" in page
    assert "Lista de opciones: Norte, Sur" in page
    assert "Archivar" not in page and "Editar" not in page
    assert client.get("/projects/templates/999").status_code == 404


def test_a_technician_uses_templates_but_does_not_change_them(client, app, team, template, source):
    with app.app_context():
        join(team, load_project(source), "tec2")
        private = new_project(team, "tec").public_id

    login(client, team["tec"])

    for path in (
        f"/projects/templates/{template}/edit",
        f"/projects/{private}/template",
        f"/projects/{source}/template",
    ):
        assert client.get(path).status_code == 403
        assert client.post(path).status_code == 403

    for action in ("archive", "restore"):
        assert client.post(f"/projects/templates/{template}/{action}").status_code == 403

    # Ni siquiera de un proyecto que gestiona.
    assert "Guardar como plantilla" not in plain_text(client.get(f"/projects/{private}"))


def test_only_who_manages_the_project_makes_it_a_template(client, app, team):
    """Un Supervisor invitado a un proyecto privado no puede mostrarlo a todo el personal."""
    with app.app_context():
        project = new_project(team, "tec", members=("sup",))
        hidden = new_project(team, "tec2")
        guest, unseen = project.public_id, hidden.public_id

    login(client, team["sup"])

    assert client.get(f"/projects/{guest}").status_code == 200
    assert "Guardar como plantilla" not in plain_text(client.get(f"/projects/{guest}"))
    assert client.post(f"/projects/{guest}/template", data={"nombre": "Suya"}).status_code == 403
    assert client.get(f"/projects/{unseen}/template").status_code == 404

    with app.app_context():
        assert db.session.scalar(db.select(PlantillaProyecto)) is None


def test_saving_from_the_page_and_replacing_it(client, app, team, source):
    login(client, team["sup"])
    path = f"/projects/{source}/template"
    page = client.get(path)
    assert 'value="Cambio de sede"' in page.get_data(as_text=True)
    assert "7 estados" not in plain_text(page) and "6 estados, 1 etiqueta y 2 campos" in plain_text(page)

    saved = client.post(path, data={"nombre": "Mudanza"}, follow_redirects=True)
    assert "se guardó como la plantilla «Mudanza»" in plain_text(saved)

    again = client.post(path, data={"nombre": "mudanza"})
    assert "Ya hay una plantilla con ese nombre" in plain_text(again)
    number = re.search(r'name="reemplazar" value="(\d+)"', again.get_data(as_text=True)).group(1)

    done = client.post(path, data={"nombre": "mudanza", "reemplazar": number}, follow_redirects=True)
    assert "se guardó como la plantilla «mudanza»" in plain_text(done)

    with app.app_context():
        assert db.session.scalars(db.select(PlantillaProyecto.version)).all() == [2]


def test_editing_archiving_and_restoring_from_the_page(client, app, team, template):
    login(client, team["sup"])
    path = f"/projects/templates/{template}"
    page = client.post(f"{path}/edit", data={"nombre": "<b>Sede</b>", "version": 1}, follow_redirects=True)
    assert "&lt;b&gt;Sede&lt;/b&gt;" in page.get_data(as_text=True)
    assert "Escribe el nombre" in plain_text(client.post(f"{path}/edit", data={"nombre": " ", "version": 2}))
    late = client.post(f"{path}/edit", data={"nombre": "Otro", "version": 1}, follow_redirects=True)
    assert "Otra persona cambió esta plantilla" in plain_text(late)

    archived = plain_text(client.post(f"{path}/archive", follow_redirects=True))
    assert "ya no se ofrece" in archived and "Usar esta plantilla" not in archived
    assert "Todavía no hay plantillas" in plain_text(client.get("/projects/templates"))
    assert "Sede" in plain_text(client.get("/projects/templates?vista=archivadas"))

    client.post("/logout")
    login(client, team["tec"])
    assert client.get(path).status_code == 404
    assert "Sede" not in plain_text(client.get("/projects/templates?vista=archivadas"))

    client.post("/logout")
    login(client, team["admin"])
    assert "se puede usar otra vez" in plain_text(client.post(f"{path}/restore", follow_redirects=True))


def test_a_technician_creates_a_private_project_with_a_template(client, app, team, template):
    login(client, team["tec"])
    page = client.get(f"/projects/new?plantilla={template}")
    text = page.get_data(as_text=True)

    assert "Con la plantilla «Mudanza»" in plain_text(page)
    assert "ocupan 9 días laborales" in plain_text(page)
    assert 'name="metodologia"' not in text and 'name="fecha_fin"' not in text
    assert re.search(r'name="fecha_inicio"\s+type="date"\s+value="\d{4}-', text)

    data = {"plantilla": template, "nombre": "Mi mudanza", "fecha_inicio": "2027-03-01"}
    # Lo que intente forzar se ignora: la forma de trabajo y el término son los de la plantilla.
    done = client.post(
        "/projects/new", data=data | {"metodologia": "KANBAN", "fecha_fin": "2030-01-01"}, follow_redirects=True
    )
    assert "fue creado" in plain_text(done)

    with app.app_context():
        project = db.session.scalar(db.select(Proyecto).where(Proyecto.nombre == "Mi mudanza"))
        assert (project.metodologia, project.fecha_fin) == ("CLASICO", date(2027, 3, 11))
        assert len(tasks_of(project)) == 5

    team_one = client.post("/projects/new", data=data | {"visibilidad": "DE_EQUIPO", "grupo_id": team["group_id"]})
    assert team_one.status_code == 200

    with app.app_context():
        assert db.session.scalar(db.select(db.func.count(Proyecto.id))) == 2


def test_the_form_says_everything_that_is_wrong(client, app, team, template):
    login(client, team["tec"])

    for start, message in (("", "Elige cuándo empieza"), ("1999-12-31", "entre los años"), ("ayer", "entre los años")):
        page = plain_text(client.post("/projects/new", data={"plantilla": template, "fecha_inicio": start}))
        assert message in page
        assert "Escribe el nombre del proyecto." in page
        assert "Con la plantilla «Mudanza»" in page

    late = {"plantilla": template, "nombre": "Tarde", "fecha_inicio": "2100-12-30"}
    assert "terminaría después del año 2100" in plain_text(client.post("/projects/new", data=late))

    with app.app_context():
        assert db.session.scalar(db.select(db.func.count(Proyecto.id))) == 1


@pytest.mark.parametrize("wanted", ["999", "abc", "99999999999999999999", "archivada"])
def test_a_template_that_cannot_be_used_sends_back_to_the_gallery(client, app, team, template, wanted):
    if wanted == "archivada":
        with app.app_context():
            set_archived(db.session.get(PlantillaProyecto, template), True, actor=who(team, "sup"))
            db.session.commit()
            wanted = str(template)

    login(client, team["tec"])

    for response in (
        client.get(f"/projects/new?plantilla={wanted}", follow_redirects=True),
        client.post("/projects/new", data={"plantilla": wanted, "nombre": "X"}, follow_redirects=True),
    ):
        assert "Esa plantilla ya no se puede usar" in plain_text(response)

    with app.app_context():
        assert db.session.scalar(db.select(db.func.count(Proyecto.id))) == 1


def test_a_template_without_dates_asks_for_them_as_always(client, app, team):
    with app.app_context():
        project = new_project(team, "sup", metodologia="KANBAN")
        template = save(team, project.public_id, "Tablero").id

    login(client, team["tec"])
    page = client.get(f"/projects/new?plantilla={template}")
    assert "Kanban Sin tareas 5 estados Sin fechas" in plain_text(page)
    assert 'name="fecha_fin"' in page.get_data(as_text=True)
    done = client.post("/projects/new", data={"plantilla": template, "nombre": "Mesa"}, follow_redirects=True)
    assert "fue creado" in plain_text(done)
    assert "no trae tareas" in plain_text(client.get(f"/projects/templates/{template}"))


def test_the_dependencies_of_the_new_project_are_met(app, team, source):
    with app.app_context():
        project = use(team, save(team, source))
        workdays = Workdays()
        found = db.session.scalars(
            db.select(TareaDependencia).where(TareaDependencia.proyecto_id == project.id)
        ).all()

        assert len(found) == 2
        assert [problem_of(item, workdays) for item in found] == [None, None]


def test_the_thumbnail_fits_its_frame(app, team, source):
    with app.app_context():
        view = view_of(save(team, source))

        assert [bar.milestone for bar in view.thumbnail] == [False, True]
        assert all(0 <= bar.x and bar.x + bar.width <= 390 for bar in view.thumbnail if not bar.milestone)
