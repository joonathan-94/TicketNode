"""Formularios de requerimientos (docs/06, RN-300): solicitudes habituales con sus preguntas.

El Administrador los define con un conjunto cerrado de tipos; lo respondido se valida aquí y se
copia en el ticket. Nada hace commit.
"""

from collections.abc import Mapping

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError

from ..audit.service import AuditAction, record_admin_event
from ..cleaning import single_line
from ..extensions import db
from ..models import Categoria, FormularioRequerimiento, RequestFieldType, Ticket, User
from ..models.formulario_requerimiento import (
    MAX_FORM_DESCRIPTION_LENGTH,
    MAX_FORM_NAME_LENGTH,
    REQUEST_FIELD_LABELS,
)
from ..query_params import parse_date
from .service import TicketRuleError

MAX_FIELDS = 10
MAX_LABEL_LENGTH = 80
MAX_OPTIONS = 30
MAX_ANSWER_LENGTH = 300
YES_NO = ("Sí", "No")


def list_forms() -> list[FormularioRequerimiento]:
    return list(
        db.session.scalars(
            db.select(FormularioRequerimiento).order_by(
                FormularioRequerimiento.activo.desc(), func.lower(FormularioRequerimiento.nombre)
            )
        )
    )


def available_forms() -> list[FormularioRequerimiento]:
    """Los que se ofrecen al crear: activos y con su categoría activa."""
    return list(
        db.session.scalars(
            db.select(FormularioRequerimiento)
            .join(Categoria, Categoria.id == FormularioRequerimiento.categoria_id)
            .where(FormularioRequerimiento.activo, Categoria.activo)
            .order_by(func.lower(FormularioRequerimiento.nombre))
        )
    )


def save_form(
    form: FormularioRequerimiento | None,
    *,
    name: str,
    description: str,
    category_id: int | None,
    rows: list[Mapping],
    actor: User,
) -> FormularioRequerimiento:
    """Crea o cambia un formulario. `rows` son las preguntas en orden; una sin texto se quita."""
    name = single_line(name or "") or ""
    description = single_line(description or "") or None

    if not name:
        raise TicketRuleError("Escribe el nombre del formulario.")

    if len(name) > MAX_FORM_NAME_LENGTH:
        raise TicketRuleError(f"El nombre admite hasta {MAX_FORM_NAME_LENGTH} caracteres.")

    if description and len(description) > MAX_FORM_DESCRIPTION_LENGTH:
        raise TicketRuleError(
            f"La descripción admite hasta {MAX_FORM_DESCRIPTION_LENGTH} caracteres."
        )

    category = db.session.get(Categoria, category_id or 0)

    # La que ya tenía puede conservarse aunque se haya desactivado.
    if category is None or (
        not category.activo and (form is None or form.categoria_id != category.id)
    ):
        raise TicketRuleError("Elige una categoría activa.")

    fields = _clean_fields(rows, form)
    before = None if form is None else _described(form)

    try:
        with db.session.begin_nested():
            if form is None:
                form = FormularioRequerimiento()
                db.session.add(form)

            form.nombre = name
            form.descripcion = description
            form.categoria = category
            form.campos = fields
            form.usuario_modificacion_id = actor.id
            form.fecha_modificacion = func.now()
    except IntegrityError:
        raise TicketRuleError("Ya hay un formulario con ese nombre.") from None

    after = _described(form)

    if before != after:
        _audit(
            AuditAction.CATALOGO_CREADO if before is None else AuditAction.CATALOGO_MODIFICADO,
            form,
            actor,
            old=before,
            new=after,
        )

    return form


def switch_form(form: FormularioRequerimiento, active: bool, *, actor: User) -> bool:
    if form.activo == active:
        return False

    form.activo = active
    action = AuditAction.CATALOGO_ACTIVADO if active else AuditAction.CATALOGO_DESACTIVADO
    _audit(action, form, actor)

    return True


def _clean_fields(rows, form) -> list[dict]:
    known = [field["clave"] for field in (form.campos if form else [])]
    used = max((int(key) for key in known), default=0)
    fields, labels = [], set()

    for row in rows:
        label = single_line(row.get("etiqueta") or "")

        if not label:
            continue

        if len(label) > MAX_LABEL_LENGTH:
            raise TicketRuleError(f"Cada pregunta admite hasta {MAX_LABEL_LENGTH} caracteres.")

        if label.lower() in labels:
            raise TicketRuleError(f"La pregunta «{label}» está repetida.")

        labels.add(label.lower())
        kind = row.get("tipo")

        if kind not in REQUEST_FIELD_LABELS:
            raise TicketRuleError("Elige el tipo de cada pregunta.")

        options = []

        if kind == RequestFieldType.LISTA:
            lines = (single_line(line) for line in (row.get("opciones") or "").splitlines())
            options = list(dict.fromkeys(line[:MAX_ANSWER_LENGTH] for line in lines if line))

            if not options or len(options) > MAX_OPTIONS:
                raise TicketRuleError(f"«{label}» necesita entre 1 y {MAX_OPTIONS} opciones.")

        key = row.get("clave")

        if key not in known:
            used += 1
            key = str(used)

        fields.append(
            {
                "clave": key,
                "etiqueta": label,
                "tipo": kind,
                "obligatorio": bool(row.get("obligatorio")),
                "opciones": options,
            }
        )

    if not fields:
        raise TicketRuleError("Agrega al menos una pregunta.")

    if len(fields) > MAX_FIELDS:
        raise TicketRuleError(f"Un formulario admite hasta {MAX_FIELDS} preguntas.")

    return fields


def clean_answers(
    form: FormularioRequerimiento, raw: Mapping
) -> tuple[list[dict], dict[str, str]]:
    """Lo respondido (`dato-<clave>`) validado, y los errores por clave. Lo que no se respondió y
    no era obligatorio no se guarda."""
    answers, errors = [], {}

    for field in form.campos:
        value = single_line(raw.get(f"dato-{field['clave']}") or "") or ""
        problem = None

        if not value:
            if field["obligatorio"]:
                problem = "Responde esta pregunta."
        elif len(value) > MAX_ANSWER_LENGTH:
            problem = f"Máximo {MAX_ANSWER_LENGTH} caracteres."
        elif field["tipo"] == RequestFieldType.LISTA and value not in field["opciones"]:
            problem = "Elige una opción de la lista."
        elif field["tipo"] == RequestFieldType.SI_NO and value not in YES_NO:
            problem = "Elige sí o no."
        elif field["tipo"] == RequestFieldType.FECHA:
            day = parse_date(value)

            if day is None:
                problem = "Escribe una fecha válida."
            else:
                value = f"{day:%d-%m-%Y}"

        if problem:
            errors[field["clave"]] = problem
        elif value:
            answers.append({"pregunta": field["etiqueta"], "respuesta": value})

    return answers, errors


def attach_answers(ticket: Ticket, form: FormularioRequerimiento, answers: list[dict]) -> None:
    ticket.formulario_id = form.id
    ticket.datos_formulario = answers


def _described(form: FormularioRequerimiento) -> dict:
    return {
        "nombre": form.nombre,
        "descripcion": form.descripcion,
        "categoria": form.categoria.nombre,
        "preguntas": [
            f"{field['etiqueta']} ({REQUEST_FIELD_LABELS[field['tipo']]}"
            f"{', obligatoria' if field['obligatorio'] else ''})"
            + (f": {', '.join(field['opciones'])}" if field["opciones"] else "")
            for field in form.campos
        ],
    }


def _audit(action, form, actor, *, old=None, new=None) -> None:
    record_admin_event(
        action,
        actor=actor,
        entity_type="formulario_requerimiento",
        entity_id=form.id,
        detail=f"Formulario «{form.nombre}».",
        old_value=old,
        new_value=new,
    )
