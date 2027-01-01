"""La prioridad sugerida por impacto y urgencia (docs/06, RN-298).

Solo sugiere: nunca cambia la prioridad de un ticket. Nada hace commit.
"""

from ..audit.service import AuditAction, record_admin_event
from ..extensions import db
from ..models import CeldaPrioridad, Prioridad, User
from ..models.ticket import IMPACT_LABELS, URGENCY_LABELS
from .service import TicketRuleError

# El valor inicial de cada (impacto, urgencia), por el código de la prioridad.
_DEFAULTS = {
    (1, 1): "BAJA",
    (1, 2): "BAJA",
    (1, 3): "MEDIA",
    (2, 1): "BAJA",
    (2, 2): "MEDIA",
    (2, 3): "ALTA",
    (3, 1): "MEDIA",
    (3, 2): "ALTA",
    (3, 3): "CRITICA",
}


def matrix() -> dict[tuple[int, int], Prioridad]:
    """La prioridad de cada celda. Una desactivada no se sugiere."""
    priorities = list(db.session.scalars(db.select(Prioridad)))
    by_code = {priority.codigo: priority for priority in priorities}
    cells = {cell: by_code.get(code) for cell, code in _DEFAULTS.items()}

    for cell in db.session.scalars(db.select(CeldaPrioridad)):
        cells[(cell.impacto, cell.urgencia)] = cell.prioridad

    return {key: value for key, value in cells.items() if value is not None and value.activo}


def suggested_priority(impact: int | None, urgency: int | None) -> Prioridad | None:
    if impact is None or urgency is None:
        return None

    # En una sola consulta: la usa el detalle de cada ticket. La casilla guardada gana sobre
    # el valor inicial.
    found = db.session.execute(
        db.select(Prioridad, CeldaPrioridad.id)
        .outerjoin(
            CeldaPrioridad,
            db.and_(
                CeldaPrioridad.prioridad_id == Prioridad.id,
                CeldaPrioridad.impacto == impact,
                CeldaPrioridad.urgencia == urgency,
            ),
        )
        .where(
            db.or_(
                CeldaPrioridad.id.is_not(None),
                Prioridad.codigo == _DEFAULTS.get((impact, urgency)),
            )
        )
        .order_by(CeldaPrioridad.id.desc().nulls_last())
        .limit(1)
    ).first()

    return found[0] if found is not None and found[0].activo else None


def matrix_for_script() -> dict[str, dict]:
    return {
        f"{impact}-{urgency}": {"id": priority.id, "name": priority.nombre}
        for (impact, urgency), priority in matrix().items()
    }


def save_matrix(chosen: dict[tuple[int, int], int], *, actor: User) -> bool:
    """Guarda las celdas que cambian. Devuelve False si no cambia ninguna."""
    current = matrix()
    stored = {
        (cell.impacto, cell.urgencia): cell
        for cell in db.session.scalars(db.select(CeldaPrioridad).with_for_update())
    }
    old, new = {}, {}

    for key in _DEFAULTS:
        priority = db.session.get(Prioridad, chosen.get(key) or 0)
        before = current.get(key)

        if priority is None or not priority.activo:
            raise TicketRuleError("Elige una prioridad activa en cada casilla.")

        if before is not None and before.id == priority.id:
            continue

        cell = stored.get(key)

        if cell is None:
            cell = CeldaPrioridad(impacto=key[0], urgencia=key[1])
            db.session.add(cell)

        cell.prioridad = priority
        cell.usuario_modificacion_id = actor.id
        cell.fecha_modificacion = db.func.now()
        label = f"{IMPACT_LABELS[key[0]]} / {URGENCY_LABELS[key[1]]}"
        old[label] = None if before is None else before.nombre
        new[label] = priority.nombre

    if not new:
        return False

    record_admin_event(
        AuditAction.CATALOGO_MODIFICADO,
        actor=actor,
        entity_type="matriz_prioridad",
        old_value=old,
        new_value=new,
    )

    return True
