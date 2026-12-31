"""Carga de las plantillas de proyecto de demostración (solo desarrollo).

La llama `seed-demo-projects`. Una plantilla se reconoce por su nombre, también si alguien la
archivó: volver a ejecutarla no la duplica ni la cambia.
"""

from collections.abc import Iterator

from sqlalchemy import func

from ..extensions import db
from ..models import PlantillaProyecto, Prioridad, TipoTarea, User
from ..projects.template_content import (
    Content,
    TemplateField,
    TemplateLabel,
    TemplateLink,
    TemplateState,
    TemplateTask,
    default_content,
)
from ..projects.templates import store_template
from .demo_projects_data import DemoTask
from .demo_templates_data import DEMO_TEMPLATES, DemoTemplate


def seed_demo_templates(author: User) -> int:
    """Guarda las que falten; devuelve cuántas. No hace commit."""
    existing = set(db.session.scalars(db.select(func.lower(PlantillaProyecto.nombre))))
    kinds = dict(db.session.execute(db.select(TipoTarea.codigo, TipoTarea.id)).all())
    priorities = dict(db.session.execute(db.select(Prioridad.codigo, Prioridad.id)).all())
    missing = [item for item in DEMO_TEMPLATES if item.name.lower() not in existing]

    for item in missing:
        store_template(
            {"nombre": item.name, "descripcion": item.description},
            item.method,
            _content(item, kinds, priorities),
            actor=author,
        )

    return len(missing)


def _content(item: DemoTemplate, kinds: dict[str, int], priorities: dict[str, int]) -> Content:
    rows = list(_flat(item.tasks, None))
    index = {task.title: number for number, (task, _parent) in enumerate(rows)}
    labels = [name for name, _tone in item.labels]

    return Content(
        estados=[TemplateState(*state) for state in item.states]
        or default_content(item.method).estados,
        etiquetas=[TemplateLabel(*label) for label in item.labels],
        campos=[TemplateField(name, kind, list(options)) for name, kind, options in item.fields],
        tareas=[
            TemplateTask(
                titulo=task.title,
                descripcion=task.description,
                tipo_id=kinds.get(task.kind),
                prioridad_id=priorities.get(task.priority),
                estimacion=task.hours,
                etiquetas=[labels.index(name) for name in task.labels],
                pasos=[text for text, _done in task.steps],
                dentro_de=None if parent is None else index[parent.title],
                inicio=task.start,
                fin=task.end,
            )
            for task, parent in rows
        ],
        dependencias=[
            TemplateLink(index[title], number, kind, days)
            for number, (task, _parent) in enumerate(rows)
            for title, kind, days in task.waits
        ],
    )


def _flat(
    tasks: tuple[DemoTask, ...], parent: DemoTask | None
) -> Iterator[tuple[DemoTask, DemoTask | None]]:
    for task in tasks:
        yield task, parent
        yield from _flat(task.children, task)
