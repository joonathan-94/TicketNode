"""Crear un proyecto con una plantilla (docs/06, RN-209).

El proyecto es una copia: cambiar la plantilla después no lo toca. Las tareas se escriben juntas y no
de a una con `create_task`, que con cientos haría miles de consultas; por eso lo que ese servicio
comprueba aquí ya viene comprobado (`template_content.parse`). Nada hace commit.
"""

from collections import defaultdict
from datetime import date

from ..cleaning import parse_decimal
from ..extensions import db
from ..models import (
    CampoPersonalizado,
    Etiqueta,
    OpcionCampo,
    PlantillaProyecto,
    Prioridad,
    ProjectEvent,
    Proyecto,
    Tarea,
    TareaDependencia,
    TareaEtiqueta,
    TareaObservador,
    TareaPaso,
    TipoTarea,
    User,
)
from ..models.tipo_tarea import MILESTONE_CODE
from ..query_params import parse_date
from ..tasks.dates import update_all_containers
from ..tasks.dependencies import told
from ..tasks.service import BACKLOG_STEP, default_state
from ..tasks.validation import FIRST_YEAR, LAST_YEAR
from ..tasks.workdays import ONE_DAY, Workdays
from .base import ProjectDataError
from .history import category_context, record_event
from .service import create_project
from .template_content import Content, parse
from .validation import clean_project_data


def create_from_template(
    template: PlantillaProyecto, raw: dict, *, actor: User, member_ids: list[int]
) -> Proyecto:
    """Crea un proyecto como `create_project`, con lo que trae la plantilla. Si sus tareas tienen
    días, `raw` dice cuándo empieza y su término se calcula."""
    content = parse(template.estructura)
    raw = {**raw, "metodologia": template.metodologia}
    days: list[date] = []

    if content.days:
        days = _workdays_from(_start(raw, actor), content.days)

        if days[-1].year > LAST_YEAR:
            raise ProjectDataError(
                {"fecha_inicio": f"Desde ese día, el proyecto terminaría después del año {LAST_YEAR}."}
            )

        raw["fecha_fin"] = days[-1].isoformat()

    project = create_project(
        raw,
        actor=actor,
        member_ids=member_ids,
        states=[(s.nombre, s.categoria, s.tono, s.limite_en_curso) for s in content.estados],
        template=template.nombre,
    )
    _add_fields(project, content)
    labels = _add_labels(project, content)
    _add_tasks(project, content, labels, days, actor)
    db.session.flush()
    db.session.expire(project)

    return project


def _start(raw: dict, actor: User) -> date:
    text = (raw.get("fecha_inicio") or "").strip()
    start = parse_date(text) if text else None

    if start is not None and FIRST_YEAR <= start.year <= LAST_YEAR:
        return start

    problem = (
        "Elige cuándo empieza: las demás fechas se calculan desde ese día."
        if not text
        else f"Escribe una fecha entre los años {FIRST_YEAR} y {LAST_YEAR}."
    )

    try:
        # Lo demás que esté mal, para que se vea todo junto.
        clean_project_data({**raw, "fecha_inicio": None, "fecha_fin": None}, actor=actor)
    except ProjectDataError as error:
        raise ProjectDataError({**error.problems, "fecha_inicio": problem}) from error

    raise ProjectDataError({"fecha_inicio": problem})


def _workdays_from(start: date, count: int) -> list[date]:
    """Los `count` primeros días laborales desde `start`."""
    workdays = Workdays()
    days = [workdays.starting(start)]

    while len(days) < count:
        days.append(workdays.starting(days[-1] + ONE_DAY))

    return days


# --- La configuración ------------------------------------------------------------------------


def _add_labels(project: Proyecto, content: Content) -> list[Etiqueta]:
    labels = [
        Etiqueta(proyecto_id=project.id, nombre=item.nombre, tono=item.tono)
        for item in content.etiquetas
    ]
    db.session.add_all(labels)
    db.session.flush()

    return labels


def _add_fields(project: Proyecto, content: Content) -> None:
    fields = [
        CampoPersonalizado(proyecto_id=project.id, nombre=item.nombre, tipo=item.tipo, orden=order)
        for order, item in enumerate(content.campos, start=1)
    ]
    db.session.add_all(fields)
    db.session.flush()
    db.session.add_all(
        OpcionCampo(campo_id=each.id, nombre=name, orden=order)
        for each, item in zip(fields, content.campos, strict=True)
        for order, name in enumerate(item.opciones, start=1)
    )


# --- Las tareas ------------------------------------------------------------------------------


def _add_tasks(
    project: Proyecto, content: Content, labels: list[Etiqueta], days: list[date], actor: User
) -> None:
    tasks = _write_tasks(project, content, days, actor)

    for task, item in zip(tasks, content.tareas, strict=True):
        db.session.add(TareaObservador(tarea_id=task.id, usuario_id=actor.id))
        db.session.add_all(
            TareaEtiqueta(tarea_id=task.id, etiqueta_id=labels[index].id, proyecto_id=project.id)
            for index in item.etiquetas
        )
        db.session.add_all(
            TareaPaso(tarea_id=task.id, texto=text, orden=order)
            for order, text in enumerate(item.pasos, start=1)
        )

    waits = defaultdict(list)

    for link in content.dependencias:
        before, after = tasks[link.antes], tasks[link.despues]
        waits[link.despues].append(told(link.tipo, link.dias_espera, before))
        db.session.add(
            TareaDependencia(
                proyecto_id=project.id,
                predecesora_id=before.id,
                sucesora_id=after.id,
                tipo=link.tipo,
                dias_espera=link.dias_espera,
                agregada_por_usuario_id=actor.id,
            )
        )

    state = default_state(project)

    for index, (task, item) in enumerate(zip(tasks, content.tareas, strict=True)):
        parent = None if item.dentro_de is None else tasks[item.dentro_de]
        record_event(
            ProjectEvent.TAREA_CREADA,
            project=project,
            task=task,
            actor=actor,
            new={
                "estado": state.nombre,
                **({} if parent is None else {"dentro_de": f"{parent.codigo} {parent.titulo}"}),
                **({"dependencia": waits[index]} if waits[index] else {}),
            },
            context=category_context(state),
        )

    db.session.flush()
    update_all_containers(tasks)


def _write_tasks(
    project: Proyecto, content: Content, days: list[date], actor: User
) -> list[Tarea]:
    """Las tareas, en el orden de la plantilla. Se escriben por niveles: cada una necesita el
    número de la que la contiene."""
    state = default_state(project)
    kinds = {
        kind.id: kind for kind in db.session.scalars(db.select(TipoTarea).where(TipoTarea.activo))
    }
    priorities = set(db.session.scalars(db.select(Prioridad.id).where(Prioridad.activo)))
    levels = content.levels()
    positions: dict[int | None, int] = defaultdict(int)
    tasks: list[Tarea] = []

    for item, level in zip(content.tareas, levels, strict=True):
        positions[item.dentro_de] += 1
        # Un tipo o una prioridad que se desactivó no se usa en tareas nuevas.
        kind = kinds.get(item.tipo_id)
        milestone = kind is not None and kind.codigo == MILESTONE_CODE
        tasks.append(
            Tarea(
                proyecto_id=project.id,
                nivel=level,
                posicion=positions[item.dentro_de],
                orden_backlog=(len(tasks) + 1) * BACKLOG_STEP,
                titulo=item.titulo,
                descripcion=item.descripcion,
                tipo_id=None if kind is None else kind.id,
                estado_id=state.id,
                prioridad_id=item.prioridad_id if item.prioridad_id in priorities else None,
                fecha_inicio=None if item.inicio is None or milestone else days[item.inicio],
                fecha_fin=None if item.fin is None else days[item.fin],
                estimacion=None if milestone else parse_decimal(item.estimacion),
                usuario_creacion_id=actor.id,
            )
        )

    for level in sorted(set(levels)):
        for task, item, own in zip(tasks, content.tareas, levels, strict=True):
            if own == level:
                task.tarea_padre_id = None if item.dentro_de is None else tasks[item.dentro_de].id
                db.session.add(task)

        db.session.flush()

    return tasks
