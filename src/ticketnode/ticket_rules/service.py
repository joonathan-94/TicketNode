"""Gestión de las reglas de los tickets. Ninguna función hace commit."""

from sqlalchemy.orm import joinedload

from ..audit import AuditAction, record_admin_event
from ..cleaning import parse_int
from ..extensions import db
from ..models import Categoria, Estado, Grupo, Prioridad, ReglaTicket, Ubicacion, User
from ..models.regla_ticket import (
    MAX_TICKET_RULE_HOURS,
    MAX_TICKET_RULE_NAME_LENGTH,
    MAX_TICKET_RULE_ORDER,
    RuleTrigger,
)
from ..sla.periods import current_time
from .engine import can_be_assigned

MAX_TICKET_RULES = 100
_CHOICES = (
    ("categoria_id", Categoria),
    ("prioridad_id", Prioridad),
    ("ubicacion_id", Ubicacion),
    ("grupo_id", Grupo),
)


class TicketRuleInvalid(ValueError):
    """Cada problema con el nombre de su campo."""

    def __init__(self, problems: dict[str, str]):
        super().__init__(" ".join(problems.values()))
        self.problems = problems


def list_rules() -> list[ReglaTicket]:
    return list(
        db.session.scalars(
            db.select(ReglaTicket)
            .where(ReglaTicket.activo)
            .options(
                joinedload(ReglaTicket.estado),
                joinedload(ReglaTicket.categoria),
                joinedload(ReglaTicket.prioridad),
                joinedload(ReglaTicket.ubicacion),
                joinedload(ReglaTicket.grupo),
                joinedload(ReglaTicket.tecnico),
            )
            .order_by(ReglaTicket.orden, ReglaTicket.id)
        )
    )


def broken(rule: ReglaTicket) -> bool:
    """Si algo de lo que asigna ya no está disponible."""
    return bool(
        (rule.grupo and not rule.grupo.activo)
        or (rule.tecnico and not can_be_assigned(rule.tecnico))
    )


def save_rule(
    rule: ReglaTicket | None,
    raw: dict,
    *,
    actor: User,
    trigger: RuleTrigger = RuleTrigger.AL_CREAR,
) -> ReglaTicket:
    if rule is not None:
        trigger = RuleTrigger(rule.disparador)

    values = _clean(raw, rule, trigger)

    if rule is None:
        if len(list_rules()) >= MAX_TICKET_RULES:
            raise TicketRuleInvalid({"nombre": f"Se admiten hasta {MAX_TICKET_RULES} reglas."})

        rule = ReglaTicket(usuario_creacion_id=actor.id, disparador=trigger.value, **values)
        db.session.add(rule)
        db.session.flush()
        _audit(AuditAction.REGLA_TICKET_CREADA, rule, actor, "Creada apagada.")

        return rule

    changed = [name for name, value in values.items() if getattr(rule, name) != value]

    if changed:
        for name in changed:
            setattr(rule, name, values[name])

        # Otro plazo u otras condiciones valen como recién encendida (RN-294).
        if rule.encendida and set(changed) - {"nombre", "orden"}:
            rule.encendida_desde = current_time()

        _touch(rule, actor, "Cambiado: " + ", ".join(sorted(changed)))

    return rule


def switch_rule(rule: ReglaTicket, on: bool, *, actor: User) -> None:
    if rule.encendida != on:
        rule.encendida = on
        rule.encendida_desde = current_time() if on else None
        _touch(rule, actor, "Encendida" if on else "Apagada")


def remove_rule(rule: ReglaTicket, *, actor: User) -> None:
    rule.activo = rule.encendida = False
    rule.encendida_desde = None
    _touch(rule, actor, "Quitada")


def _touch(rule: ReglaTicket, actor: User, detail: str) -> None:
    rule.mark_modified(actor)
    db.session.flush()
    _audit(AuditAction.REGLA_TICKET_MODIFICADA, rule, actor, detail)


def _audit(action: AuditAction, rule: ReglaTicket, actor: User, detail: str) -> None:
    record_admin_event(
        action,
        actor=actor,
        entity_type="regla_ticket",
        entity_id=rule.id,
        detail=f"«{rule.nombre}». {detail}"[:500],
    )


def _clean(raw: dict, rule: ReglaTicket | None, trigger: RuleTrigger) -> dict:
    problems: dict[str, str] = {}
    name = " ".join((raw.get("nombre") or "").split())
    order = parse_int(raw.get("orden"), maximum=MAX_TICKET_RULE_ORDER)
    timed = trigger == RuleTrigger.TIEMPO_EN_ESTADO
    values = {
        "nombre": name,
        "orden": order,
        "avisar_supervisores": bool(raw.get("avisar_supervisores")),
        "avisar_solicitantes": timed and bool(raw.get("avisar_solicitantes")),
        "avisar_tecnicos": timed and bool(raw.get("avisar_tecnicos")),
    }

    # Lo que no corresponde a este tipo de regla se descarta.
    ignored = ("grupo_id", "tecnico_id") if timed else ("estado_id", "horas")
    raw = {key: value for key, value in raw.items() if key not in ignored}

    if timed:
        _clean_time(raw, values, problems)

    if not name or len(name) > MAX_TICKET_RULE_NAME_LENGTH:
        problems["nombre"] = f"Escribe un nombre de hasta {MAX_TICKET_RULE_NAME_LENGTH} caracteres."
    elif db.session.scalar(
        db.select(ReglaTicket.id).where(
            ReglaTicket.activo,
            db.func.lower(ReglaTicket.nombre) == name.lower(),
            ReglaTicket.id != (rule.id if rule else 0),
        )
    ):
        problems["nombre"] = "Ya hay una regla con ese nombre."

    if not order:
        problems["orden"] = f"Escribe un número entre 1 y {MAX_TICKET_RULE_ORDER}."

    for field, model in _CHOICES:
        number = parse_int(raw.get(field))
        found = None if number is None else db.session.get(model, number)
        # Lo que ya tenía puede seguir aunque se haya desactivado.
        kept = rule is not None and number is not None and getattr(rule, field) == number

        if raw.get(field) and (found is None or not (found.activo or kept)):
            problems[field] = "Elige una opción de la lista."

        values[field] = None if found is None else found.id

    number = parse_int(raw.get("tecnico_id"))
    technician = None if number is None else db.session.get(User, number)
    kept = rule is not None and number is not None and rule.tecnico_id == number

    if raw.get("tecnico_id") and (
        technician is None or not (can_be_assigned(technician) or kept)
    ):
        problems["tecnico_id"] = "Elige un técnico activo de la lista."

    values["tecnico_id"] = None if technician is None else technician.id

    actions = ("grupo_id", "tecnico_id", "avisar_supervisores", "avisar_solicitantes",
               "avisar_tecnicos")

    if not any(values[action] for action in actions):
        field = "avisar_solicitantes" if timed else "grupo_id"
        problems.setdefault(field, "Elige al menos una cosa que hacer.")

    if problems:
        raise TicketRuleInvalid(problems)

    return values


def waiting_states() -> list[Estado]:
    """Los estados en los que un ticket puede quedarse esperando."""
    return list(
        db.session.scalars(db.select(Estado).where(Estado.codigo != "CERRADO").order_by(Estado.orden))
    )


def _clean_time(raw: dict, values: dict, problems: dict) -> None:
    number = parse_int(raw.get("estado_id"))
    hours = parse_int(raw.get("horas"), maximum=MAX_TICKET_RULE_HOURS)

    if number not in {state.id for state in waiting_states()}:
        problems["estado_id"] = "Elige un estado de la lista."

    if not hours:
        problems["horas"] = f"Escribe un número entre 1 y {MAX_TICKET_RULE_HOURS}."

    values["estado_id"], values["horas"] = number, hours
