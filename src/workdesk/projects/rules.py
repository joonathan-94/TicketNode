"""Las reglas de un proyecto: crearlas, cambiarlas, encenderlas y contarlas con palabras (EVO-57;
docs/06, RN-250 a RN-254).

Lo que hacen está en `tasks/automation.py`. Solo las define quien gestiona el proyecto, y eso lo
comprueban las rutas. Nada hace commit.
"""

from sqlalchemy import func
from sqlalchemy.orm import joinedload

from ..audit import AuditAction
from ..cleaning import single_line
from ..extensions import db
from ..formatting import local_day
from ..models import (
    Automatizacion,
    EjecucionAutomatizacion,
    FieldType,
    Proyecto,
    RuleEvent,
    RuleNotice,
    RuleSprint,
    TaskCategory,
)
from ..models.automatizacion import MAX_RULE_NAME_LENGTH
from ..models.proyecto import TASK_CATEGORY_LABELS
from ..models.tarea import FINISHED_CATEGORIES
from ..sla.periods import current_time
from ..tasks.queries import list_priorities, list_task_types
from .base import (
    ProjectDataError,
    ProjectRuleError,
    audit_project,
    flush_unique,
    full_name,
    lock_editable,
)
from .fields import active_fields
from .labels import active_labels
from .states import active_states

MAX_RULES = 30
RUNS_PER_PAGE = 20

# Lo que lleva la condición de una casilla en lugar de un id: «custom:si».
CHECKED = "si"

EVENT_TEXTS = {
    RuleEvent.ASIGNADA: "Una tarea recibe un responsable nuevo",
    RuleEvent.VENCIDA: "Una tarea vence sin terminar",
    RuleEvent.DESDE_TICKET: "Se crea una tarea desde un ticket",
}
SPRINT_TEXTS = {
    RuleSprint.EN_CURSO: "El sprint en curso",
    RuleSprint.PROXIMO: "El próximo sprint",
}
NOTICE_TEXTS = {
    RuleNotice.RESPONSABLES: "A sus responsables",
    RuleNotice.SEGUIDORES: "A quienes la siguen",
    RuleNotice.GESTION: "A los Responsables del proyecto",
}

# Los datos de una regla, con el nombre que tienen en el formulario y su columna. El evento y el
# campo personalizado ocupan más de una y van aparte.
_COLUMNS = {
    "condicion_tipo": "condicion_tipo_id",
    "condicion_prioridad": "condicion_prioridad_id",
    "condicion_etiqueta": "condicion_etiqueta_id",
    "accion_estado": "accion_estado_id",
    "accion_responsable": "accion_responsable_id",
    "accion_etiqueta": "accion_etiqueta_id",
    "accion_sprint": "accion_sprint",
    "accion_aviso": "accion_aviso",
}
ACTIONS = tuple(name for name in _COLUMNS if name.startswith("accion_"))
FIELDS = ("nombre", "evento", "condicion_campo", *_COLUMNS)


# --- Leer ------------------------------------------------------------------------------------


def _with_names(statement):
    """Con lo que hace falta para contar cada regla con palabras."""
    return statement.options(
        joinedload(Automatizacion.condicion_tipo),
        joinedload(Automatizacion.condicion_prioridad),
        joinedload(Automatizacion.condicion_etiqueta),
        joinedload(Automatizacion.condicion_campo),
        joinedload(Automatizacion.condicion_opcion),
        joinedload(Automatizacion.condicion_persona),
        joinedload(Automatizacion.accion_etiqueta),
        joinedload(Automatizacion.accion_responsable),
        joinedload(Automatizacion.accion_estado),
    )


def list_rules(project: Proyecto) -> list[Automatizacion]:
    """En el orden en que se crearon, que es también en el que actúan."""
    return list(
        db.session.scalars(
            _with_names(db.select(Automatizacion))
            .where(Automatizacion.proyecto_id == project.id, Automatizacion.activo.is_(True))
            .order_by(Automatizacion.id)
        )
    )


def switched_on(event: RuleEvent, *conditions) -> list[Automatizacion]:
    """Las encendidas que esperan ese evento, en el orden en que actúan y como están ahora."""
    return list(
        db.session.scalars(
            _with_names(db.select(Automatizacion))
            .where(Automatizacion.encendida, Automatizacion.evento == event.value, *conditions)
            .order_by(Automatizacion.id)
            .execution_options(populate_existing=True)
        )
    )


def get_rule(project: Proyecto, rule_id: int) -> Automatizacion | None:
    return db.session.scalar(
        db.select(Automatizacion).where(
            Automatizacion.id == rule_id,
            Automatizacion.proyecto_id == project.id,
            Automatizacion.activo.is_(True),
        )
    )


def last_runs(project: Proyecto) -> dict[int, tuple[int, object]]:
    """Cuántas veces actuó cada regla y cuándo fue la última, por id. Una que nunca actuó no
    aparece."""
    rows = db.session.execute(
        db.select(
            EjecucionAutomatizacion.automatizacion_id,
            func.count(),
            func.max(EjecucionAutomatizacion.fecha_hora),
        )
        .where(EjecucionAutomatizacion.proyecto_id == project.id)
        .group_by(EjecucionAutomatizacion.automatizacion_id)
    )

    return {rule_id: (count, last) for rule_id, count, last in rows}


def runs_of(rule: Automatizacion, page: int):
    return db.paginate(
        db.select(EjecucionAutomatizacion)
        .where(EjecucionAutomatizacion.automatizacion_id == rule.id)
        .options(
            joinedload(EjecucionAutomatizacion.tarea),
            joinedload(EjecucionAutomatizacion.usuario),
        )
        .order_by(EjecucionAutomatizacion.id.desc()),
        page=page,
        per_page=RUNS_PER_PAGE,
        max_per_page=RUNS_PER_PAGE,
        error_out=False,
    )


# --- Contarla con palabras -------------------------------------------------------------------


def _reaches(category: str) -> str:
    return f"Una tarea pasa a «{TASK_CATEGORY_LABELS[TaskCategory(category)]}»"


def when_text(rule: Automatizacion) -> str:
    if rule.evento == RuleEvent.CATEGORIA:
        return _reaches(rule.categoria)

    return EVENT_TEXTS[RuleEvent(rule.evento)]


def condition_texts(rule: Automatizacion) -> list[str]:
    texts = [
        f"{label}: {item.nombre}"
        for label, item in (
            ("Tipo", rule.condicion_tipo),
            ("Prioridad", rule.condicion_prioridad),
            ("Etiqueta", rule.condicion_etiqueta),
        )
        if item is not None
    ]

    if rule.condicion_campo is not None:
        texts.append(f"{rule.condicion_campo.nombre}: {_field_value(rule)}")

    return texts


def _field_value(rule: Automatizacion) -> str:
    if rule.condicion_opcion is not None:
        return rule.condicion_opcion.nombre

    return "Sí" if rule.condicion_persona is None else full_name(rule.condicion_persona)


def action_texts(rule: Automatizacion) -> dict[str, str]:
    """Lo que hace, por el nombre de cada acción y en el orden en que lo hace."""
    texts = {}

    if rule.accion_etiqueta is not None:
        texts["accion_etiqueta"] = f"Ponerle la etiqueta «{rule.accion_etiqueta.nombre}»"

    if rule.accion_sprint is not None:
        texts["accion_sprint"] = (
            "Pasarla al sprint en curso"
            if rule.accion_sprint == RuleSprint.EN_CURSO
            else "Pasarla al próximo sprint"
        )

    if rule.accion_responsable is not None:
        texts["accion_responsable"] = f"Asignarla también a {full_name(rule.accion_responsable)}"

    if rule.accion_estado is not None:
        texts["accion_estado"] = f"Pasarla a «{rule.accion_estado.nombre}»"

    if rule.accion_aviso is not None:
        who = NOTICE_TEXTS[RuleNotice(rule.accion_aviso)]
        texts["accion_aviso"] = f"Avisar {who[0].lower()}{who[1:]}"

    return texts


def broken_condition(rule: Automatizacion) -> str | None:
    """Por qué ninguna tarea puede cumplir sus condiciones, o None."""
    label, field = rule.condicion_etiqueta, rule.condicion_campo

    if label is not None and not label.activo:
        return f"La etiqueta «{label.nombre}» está archivada: ninguna tarea cumple la condición."

    if field is not None and not field.activo:
        return f"El campo «{field.nombre}» está archivado: ninguna tarea cumple la condición."

    return None


def stale_parts(project: Proyecto, rule: Automatizacion) -> list[str]:
    """Lo que la regla nombra y dejó de servir: se dice en su página, sin apagarla."""
    problems = [broken_condition(rule)]
    label, state, person = rule.accion_etiqueta, rule.accion_estado, rule.accion_responsable

    if label is not None and not label.activo:
        problems.append(f"La etiqueta «{label.nombre}» está archivada: ya no se pone.")

    if state is not None and not state.activo:
        problems.append(f"El estado «{state.nombre}» está desactivado: ya no se cambia.")

    if person is not None and person.id not in participant_ids(project):
        problems.append(f"{full_name(person)} ya no participa en el proyecto: no se le asigna.")

    if rule.accion_sprint is not None and not project.usa_sprints:
        problems.append("El proyecto ya no trabaja con sprints.")

    return [problem for problem in problems if problem]


def participant_ids(project: Proyecto) -> set[int]:
    """Quienes participan y tienen la cuenta activa."""
    return {member.usuario_id for member in project.miembros_vigentes if member.usuario.activo}


# --- Lo que se puede elegir ------------------------------------------------------------------


def rule_choices(project: Proyecto, rule: Automatizacion | None = None) -> dict[str, list]:
    """Las opciones de cada dato, como `(valor, texto)`: las mismas que valida el servicio. `rule`
    es la que se edita, que conserva lo que tiene aunque ya no se ofrezca."""

    def named(items) -> list[tuple[str, str]]:
        return [(str(item.id), item.nombre) for item in items]

    choices = {
        "evento": [(f"CATEGORIA:{code.value}", _reaches(code)) for code in TaskCategory]
        + [(code.value, text) for code, text in EVENT_TEXTS.items()],
        "condicion_tipo": named(list_task_types(rule and rule.condicion_tipo_id)),
        "condicion_prioridad": named(list_priorities(rule and rule.condicion_prioridad_id)),
        "condicion_etiqueta": named(active_labels(project)),
        "condicion_campo": _field_choices(project),
        "accion_estado": named(active_states(project)),
        "accion_responsable": [
            (str(member.usuario_id), full_name(member.usuario))
            for member in project.miembros_vigentes
            if member.usuario.activo
        ],
        "accion_etiqueta": named(active_labels(project)),
        "accion_sprint": [(code.value, text) for code, text in SPRINT_TEXTS.items()]
        if project.usa_sprints
        else [],
        "accion_aviso": [(code.value, text) for code, text in NOTICE_TEXTS.items()],
    }

    if rule is not None:
        _keep_current(rule, choices)

    return choices


def _field_choices(project: Proyecto) -> list[tuple[str, str]]:
    """Los campos que tienen valores con los que comparar: una opción, una persona o una casilla."""
    people = [
        (member.usuario_id, full_name(member.usuario))
        for member in project.miembros_vigentes
        if member.usuario.activo
    ]
    choices = []

    for field in active_fields(project):
        if field.tipo == FieldType.LISTA:
            values = [(option.id, option.nombre) for option in field.opciones_vigentes]
        elif field.tipo == FieldType.PERSONA:
            values = people
        elif field.tipo == FieldType.CASILLA:
            values = [(CHECKED, "Sí")]
        else:
            continue

        choices += [(f"{field.id}:{value}", f"{field.nombre}: {text}") for value, text in values]

    return choices


def _keep_current(rule: Automatizacion, choices: dict[str, list]) -> None:
    raw = raw_rule(rule)
    texts = {
        "condicion_etiqueta": rule.condicion_etiqueta and rule.condicion_etiqueta.nombre,
        "condicion_campo": rule.condicion_campo
        and f"{rule.condicion_campo.nombre}: {_field_value(rule)}",
        "accion_estado": rule.accion_estado and rule.accion_estado.nombre,
        "accion_responsable": rule.accion_responsable and full_name(rule.accion_responsable),
        "accion_etiqueta": rule.accion_etiqueta and rule.accion_etiqueta.nombre,
        "accion_sprint": rule.accion_sprint and SPRINT_TEXTS[RuleSprint(rule.accion_sprint)],
    }

    for name, text in texts.items():
        if text and raw[name] not in dict(choices[name]):
            choices[name].append((raw[name], f"{text} (ya no se usa)"))


def raw_rule(rule: Automatizacion) -> dict[str, str]:
    """La regla como la escribiría su formulario."""
    raw = {name: getattr(rule, column) for name, column in _COLUMNS.items()}
    raw = {name: "" if value is None else str(value) for name, value in raw.items()}
    raw["nombre"] = rule.nombre
    raw["evento"] = f"{rule.evento}:{rule.categoria}" if rule.categoria else rule.evento
    raw["condicion_campo"] = ""

    if rule.condicion_campo_id is not None:
        value = rule.condicion_opcion_id or rule.condicion_persona_id or CHECKED
        raw["condicion_campo"] = f"{rule.condicion_campo_id}:{value}"

    return raw


# --- Escribir --------------------------------------------------------------------------------


def add_rule(project: Proyecto, raw: dict, *, actor) -> Automatizacion:
    """Crea una regla, apagada: primero se ve qué haría y después se enciende."""
    lock_editable(project)

    count = db.session.scalar(
        db.select(func.count(Automatizacion.id)).where(
            Automatizacion.proyecto_id == project.id, Automatizacion.activo.is_(True)
        )
    )

    if count >= MAX_RULES:
        raise ProjectRuleError(f"Un proyecto admite hasta {MAX_RULES} reglas.")

    values = _clean(project, raw)
    rule = Automatizacion(proyecto_id=project.id, usuario_creacion_id=actor.id, **values)

    with db.session.begin_nested():
        db.session.add(rule)
        _flush_name()

    described = _described(rule)
    del described["nombre"]
    _audit(project, actor, rule, new=described)

    return rule


def update_rule(
    rule: Automatizacion, raw: dict, *, actor, expected_version: int | None
) -> bool:
    """`False`, sin auditar, si nada cambió. Una encendida lo sigue estando, pero solo para lo que
    pase desde ahora."""
    project = rule.proyecto
    _open(rule)

    if rule.version != expected_version:
        raise ProjectRuleError(
            "Otra persona cambió esta regla mientras la editabas. No se guardó nada: "
            "revisa cómo quedó y vuelve a intentarlo."
        )

    values = _clean(project, raw, rule)
    changed = {column: v for column, v in values.items() if getattr(rule, column) != v}

    if not changed:
        return False

    old = _described(rule)
    today = local_day(current_time())

    with db.session.begin_nested():
        for column, value in changed.items():
            setattr(rule, column, value)

        if rule.encendida:
            rule.encendida_desde = today

        _touch(rule, actor)
        _flush_name()

    db.session.refresh(rule)
    new = _described(rule)
    _audit(
        project,
        actor,
        rule,
        old={key: value for key, value in old.items() if value != new[key]},
        new={key: value for key, value in new.items() if value != old[key]},
    )

    return True


def switch_rule(rule: Automatizacion, on: bool, *, actor) -> bool:
    """La enciende o la apaga. `False` si ya estaba así."""
    _open(rule)

    if rule.encendida == on:
        return False

    if on and (problem := broken_condition(rule)):
        raise ProjectRuleError(f"{problem} Cambia la regla antes de encenderla.")

    today = local_day(current_time())
    rule.encendida = on
    rule.encendida_desde = today if on else None
    _touch(rule, actor)
    _audit(rule.proyecto, actor, rule, new={"situacion": "Encendida" if on else "Apagada"})

    return True


def remove_rule(rule: Automatizacion, *, actor) -> None:
    """La quita de la lista. Lo que hizo sigue en el historial de cada tarea."""
    _open(rule)
    rule.activo = rule.encendida = False
    rule.encendida_desde = None
    _touch(rule, actor)
    _audit(rule.proyecto, actor, rule, new={"situacion": "Quitada"})


def _open(rule: Automatizacion) -> None:
    lock_editable(rule.proyecto, rule)

    if not rule.activo:
        raise ProjectRuleError("Esta regla ya no existe.")


def _clean(project: Proyecto, raw: dict, rule: Automatizacion | None = None) -> dict:
    problems: dict[str, str] = {}
    name = single_line(raw.get("nombre"))

    if name is None:
        problems["nombre"] = "Ponle un nombre que diga para qué sirve."
    elif len(name) > MAX_RULE_NAME_LENGTH:
        problems["nombre"] = f"Máximo {MAX_RULE_NAME_LENGTH} caracteres."

    chosen = {}

    for field, choices in rule_choices(project, rule).items():
        chosen[field] = raw.get(field) or None

        if chosen[field] is not None and chosen[field] not in dict(choices):
            problems[field] = "Elige una opción de la lista."

    if chosen["evento"] is None:
        problems["evento"] = "Elige cuándo actúa."

    if not any(chosen[field] for field in ACTIONS):
        problems["accion_estado"] = "Elige al menos una cosa que hacer."

    event, _colon, category = (chosen["evento"] or "").partition(":")

    if chosen["accion_sprint"] and category in FINISHED_CATEGORIES:
        problems.setdefault("accion_sprint", "Una tarea terminada ya no entra en un sprint.")

    if problems:
        raise ProjectDataError(problems)

    values = {"nombre": name, "evento": event, "categoria": category or None}

    for field, column in _COLUMNS.items():
        text = chosen[field]
        values[column] = int(text) if text and column.endswith("_id") else text

    return values | _field_condition(project, chosen["condicion_campo"], rule)


def _field_condition(project: Proyecto, text: str | None, rule: Automatizacion | None) -> dict:
    """«5:12» en sus columnas: de qué campo se trata dice si el 12 es una opción o una persona."""
    values = dict.fromkeys(
        ("condicion_campo_id", "condicion_opcion_id", "condicion_persona_id"), None
    )

    if text is None:
        return values

    field_id, _colon, value = text.partition(":")
    values["condicion_campo_id"] = int(field_id)
    field = next(field for field in project.campos if field.id == int(field_id))

    if value != CHECKED:
        column = "condicion_opcion_id" if field.tipo == FieldType.LISTA else "condicion_persona_id"
        values[column] = int(value)

    return values


def _touch(rule: Automatizacion, actor) -> None:
    rule.version += 1
    rule.mark_modified(actor)


def _flush_name() -> None:
    flush_unique(
        "uq_automatizaciones_nombre_lower", {"nombre": "Ya hay una regla con ese nombre."}
    )


def _described(rule: Automatizacion) -> dict:
    return {
        "nombre": rule.nombre,
        "cuando": when_text(rule),
        "condiciones": condition_texts(rule),
        "acciones": list(action_texts(rule).values()),
    }


def _audit(project: Proyecto, actor, rule: Automatizacion, *, old=None, new=None) -> None:
    audit_project(
        AuditAction.PROYECTO_REGLAS_MODIFICADAS,
        project,
        actor,
        old={"regla": rule.nombre, **old} if old is not None else None,
        new={"regla": rule.nombre, **(new or {})},
    )
