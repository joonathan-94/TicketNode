"""Las plantillas de proyecto: verlas, guardarlas, cambiarlas y archivarlas (docs/06, RN-209).

Lo que hay dentro de una está en `template_content.py` y crear un proyecto con ella, en
`template_use.py`. Quién puede lo deciden las rutas. Nada hace commit.
"""

from sqlalchemy import func

from ..audit import AuditAction, record_admin_event
from ..cleaning import normalize_newlines, single_line
from ..extensions import db
from ..models import PlantillaProyecto, Proyecto, User
from ..models.plantilla import MAX_TEMPLATE_DESCRIPTION_LENGTH, MAX_TEMPLATE_NAME_LENGTH
from ..models.proyecto import PROJECT_METHOD_LABELS
from .base import ProjectDataError, ProjectRuleError, flush_unique, lock_project
from .template_content import Content, content_of_project, parse

ENTITY = "plantilla_proyecto"
PAGE_SIZE = 12


class TemplateNameTakenError(ProjectDataError):
    """Ya hay una plantilla con ese nombre: `template`. Se puede reemplazar."""

    def __init__(self, template: PlantillaProyecto):
        self.template = template
        super().__init__(
            {"nombre": "Ya hay una plantilla con ese nombre: reemplázala o escribe otro."}
        )


# --- Ver -------------------------------------------------------------------------------------


def list_templates(page: int, *, method: str = "", archived: bool = False):
    statement = db.select(PlantillaProyecto).where(PlantillaProyecto.activo.is_(not archived))

    if method in PROJECT_METHOD_LABELS:
        statement = statement.where(PlantillaProyecto.metodologia == method)

    return db.paginate(
        statement.order_by(func.lower(PlantillaProyecto.nombre), PlantillaProyecto.id),
        page=page,
        per_page=PAGE_SIZE,
        max_per_page=PAGE_SIZE,
        error_out=False,
    )


# --- Guardar un proyecto ---------------------------------------------------------------------


def save_as_template(
    project: Proyecto, raw: dict, *, actor: User, replace_id: int | None = None
) -> PlantillaProyecto:
    """Guarda el proyecto como plantilla. Con el nombre de una que ya existe la reemplaza, si es la
    que la persona aceptó reemplazar (`replace_id`); si no, `TemplateNameTakenError`."""
    values = clean_template(raw)
    lock_project(project)

    return store_template(
        values,
        project.metodologia,
        content_of_project(project),
        actor=actor,
        replace_id=replace_id,
        origin=f"{project.codigo} {project.nombre}",
    )


def store_template(
    values: dict,
    method: str,
    content: Content,
    *,
    actor: User,
    replace_id: int | None = None,
    origin: str | None = None,
) -> PlantillaProyecto:
    stored = content.dump()
    parse(stored)
    template = _named(values["nombre"])

    if template is not None and template.id != replace_id:
        raise TemplateNameTakenError(template)

    if template is None:
        template = PlantillaProyecto(
            **values, metodologia=method, estructura=stored, usuario_creacion_id=actor.id
        )
        action = AuditAction.PLANTILLA_CREADA

        with db.session.begin_nested():
            db.session.add(template)
            _flush_name()
    else:
        action = AuditAction.PLANTILLA_MODIFICADA
        template.nombre = values["nombre"]
        template.metodologia = method
        template.estructura = stored

        # Reemplazar el contenido no borra lo que ya decía de sí misma.
        if values["descripcion"] is not None:
            template.descripcion = values["descripcion"]

        _touch(template, actor)

    _audit(
        action,
        template,
        actor,
        new={
            "metodologia": template.metodologia_nombre,
            "tareas": len(content.tareas),
            **({"desde": origin} if origin else {}),
        },
    )

    return template


def _named(name: str) -> PlantillaProyecto | None:
    return db.session.scalar(
        db.select(PlantillaProyecto)
        .where(func.lower(PlantillaProyecto.nombre) == func.lower(name), PlantillaProyecto.activo)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


# --- Cambiar y archivar ----------------------------------------------------------------------


def update_template(
    template: PlantillaProyecto, raw: dict, *, actor: User, expected_version: int | None
) -> bool:
    """Cambia el nombre y la descripción. `False`, sin auditar, si nada cambió."""
    values = clean_template(raw)
    _lock(template)

    if template.version != expected_version:
        raise ProjectRuleError(
            "Otra persona cambió esta plantilla mientras la editabas. No se guardó nada: "
            "revisa los datos actuales y vuelve a intentarlo."
        )

    changed = {name: value for name, value in values.items() if getattr(template, name) != value}

    if not changed:
        return False

    old = {name: getattr(template, name) for name in changed}

    with db.session.begin_nested():
        for name, value in changed.items():
            setattr(template, name, value)

        _flush_name()

    _touch(template, actor)
    _audit(AuditAction.PLANTILLA_MODIFICADA, template, actor, old=old, new=changed)

    return True


def set_archived(template: PlantillaProyecto, archived: bool, *, actor: User) -> bool:
    """Archiva o restaura. `False` si ya estaba así."""
    _lock(template)

    if template.activo is not archived:
        return False

    try:
        with db.session.begin_nested():
            template.activo = not archived
            _flush_name()
    except ProjectDataError as error:
        raise ProjectRuleError(
            f"No se puede restaurar: ya hay otra plantilla llamada «{template.nombre}»."
        ) from error

    _touch(template, actor)
    _audit(
        AuditAction.PLANTILLA_ARCHIVADA if archived else AuditAction.PLANTILLA_RESTAURADA,
        template,
        actor,
    )

    return True


# --- Piezas comunes --------------------------------------------------------------------------


def clean_template(raw: dict) -> dict:
    problems: dict[str, str] = {}
    name = single_line(raw.get("nombre"))
    description = normalize_newlines(raw.get("descripcion") or "") or None

    if name is None:
        problems["nombre"] = "Escribe el nombre de la plantilla."
    elif len(name) > MAX_TEMPLATE_NAME_LENGTH:
        problems["nombre"] = f"Máximo {MAX_TEMPLATE_NAME_LENGTH} caracteres."

    if description is not None and len(description) > MAX_TEMPLATE_DESCRIPTION_LENGTH:
        problems["descripcion"] = f"Máximo {MAX_TEMPLATE_DESCRIPTION_LENGTH} caracteres."

    if problems:
        raise ProjectDataError(problems)

    return {"nombre": name, "descripcion": description}


def _lock(template: PlantillaProyecto) -> None:
    db.session.refresh(template, with_for_update=True)


def _flush_name() -> None:
    flush_unique(
        "uq_plantillas_proyecto_nombre_lower", {"nombre": "Ya hay una plantilla con ese nombre."}
    )


def _touch(template: PlantillaProyecto, actor: User) -> None:
    template.version += 1
    template.mark_modified(actor)
    db.session.flush()


def _audit(action: AuditAction, template: PlantillaProyecto, actor: User, *, old=None, new=None) -> None:
    record_admin_event(
        action,
        actor=actor,
        entity_type=ENTITY,
        entity_id=template.id,
        detail=template.nombre,
        old_value=old,
        new_value=new,
    )
