"""Gestión de las reglas de los tickets. Ninguna función hace commit."""

from sqlalchemy.orm import joinedload

from ..audit import AuditAction, record_admin_event
from ..cleaning import parse_int
from ..extensions import db
from ..models import Categoria, Grupo, Prioridad, ReglaTicket, Ubicacion, User
from ..models.regla_ticket import MAX_TICKET_RULE_NAME_LENGTH, MAX_TICKET_RULE_ORDER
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


def save_rule(rule: ReglaTicket | None, raw: dict, *, actor: User) -> ReglaTicket:
    values = _clean(raw, rule)

    if rule is None:
        if len(list_rules()) >= MAX_TICKET_RULES:
            raise TicketRuleInvalid({"nombre": f"Se admiten hasta {MAX_TICKET_RULES} reglas."})

        rule = ReglaTicket(usuario_creacion_id=actor.id, **values)
        db.session.add(rule)
        db.session.flush()
        _audit(AuditAction.REGLA_TICKET_CREADA, rule, actor, "Creada apagada.")

        return rule

    changed = [name for name, value in values.items() if getattr(rule, name) != value]

    if changed:
        for name in changed:
            setattr(rule, name, values[name])

        _touch(rule, actor, "Cambiado: " + ", ".join(sorted(changed)))

    return rule


def switch_rule(rule: ReglaTicket, on: bool, *, actor: User) -> None:
    if rule.encendida != on:
        rule.encendida = on
        _touch(rule, actor, "Encendida" if on else "Apagada")


def remove_rule(rule: ReglaTicket, *, actor: User) -> None:
    rule.activo = rule.encendida = False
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


def _clean(raw: dict, rule: ReglaTicket | None) -> dict:
    problems: dict[str, str] = {}
    name = " ".join((raw.get("nombre") or "").split())
    order = parse_int(raw.get("orden"), maximum=MAX_TICKET_RULE_ORDER)
    values = {"nombre": name, "orden": order, "avisar_supervisores": bool(raw.get("avisar_supervisores"))}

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

    if not (values["grupo_id"] or values["tecnico_id"] or values["avisar_supervisores"]):
        problems.setdefault("grupo_id", "Elige al menos una cosa que hacer.")

    if problems:
        raise TicketRuleInvalid(problems)

    return values
