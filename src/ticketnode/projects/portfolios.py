"""Los portafolios: crearlos, cambiarlos y archivarlos (docs/06, RN-239 y RN-240).

Lo que muestran está en `portfolio_view.py`. Quién puede lo deciden las rutas. Nada hace commit.
"""

from collections.abc import Iterable

from sqlalchemy import delete, func, or_

from ..audit import AuditAction, record_admin_event
from ..cleaning import normalize_newlines, single_line
from ..extensions import db
from ..models import Portafolio, PortafolioProyecto, ProjectMethod, Proyecto, User
from ..models.portafolio import (
    MAX_PORTFOLIO_DESCRIPTION_LENGTH,
    MAX_PORTFOLIO_NAME_LENGTH,
)
from .base import ProjectDataError, ProjectRuleError, flush_unique
from .queries import visible_projects_condition

ENTITY = "portafolio"


def project_options(user: User, portfolio: Portafolio | None = None) -> dict[int, str]:
    """Los proyectos que `user` puede poner en un portafolio, por id: los que ve, sin los personales
    ni los archivados. De los que ya están en él ofrece también los archivados."""
    available = Proyecto.fecha_archivado.is_(None)

    if portfolio is not None:
        available = or_(available, Proyecto.id.in_(_linked(portfolio)))

    rows = db.session.execute(
        db.select(Proyecto.id, Proyecto.public_id, Proyecto.nombre)
        .where(
            visible_projects_condition(user),
            Proyecto.metodologia != ProjectMethod.PERSONAL.value,
            available,
        )
        .order_by(func.lower(Proyecto.nombre), Proyecto.id)
    )

    return {project_id: f"P-{number} · {name}" for project_id, number, name in rows}


def create_portfolio(raw: dict, project_ids: Iterable[int], *, actor: User) -> Portafolio:
    values = clean_portfolio(raw)
    chosen = set(project_ids)
    _lock_projects(chosen)
    options = project_options(actor)
    _check_projects(chosen, options)
    portfolio = Portafolio(**values, usuario_creacion_id=actor.id)

    with db.session.begin_nested():
        db.session.add(portfolio)
        _flush_name()

    _link(portfolio, chosen)
    _audit(
        AuditAction.PORTAFOLIO_CREADO,
        portfolio,
        actor,
        new={**values, "proyectos": _names(chosen, options)},
    )

    return portfolio


def update_portfolio(
    portfolio: Portafolio,
    raw: dict,
    project_ids: Iterable[int],
    *,
    actor: User,
    expected_version: int | None,
) -> bool:
    """Cambia el nombre, la descripción y los proyectos. `False`, sin auditar, si nada cambió.

    Los proyectos que `actor` no puede ver se quedan: no aparecieron en su lista, así que dejarlos
    sin marcar no fue una decisión suya.
    """
    values = clean_portfolio(raw)
    chosen = set(project_ids)
    _lock(portfolio)

    if portfolio.version != expected_version:
        raise ProjectRuleError(
            "Otra persona cambió este portafolio mientras lo editabas. No se guardó nada: "
            "revisa los datos actuales y vuelve a intentarlo."
        )

    current = set(db.session.scalars(_linked(portfolio)))
    _lock_projects(chosen - current)
    options = project_options(actor, portfolio)
    _check_projects(chosen, options)
    added, removed = chosen - current, (current & options.keys()) - chosen
    changed = {name: value for name, value in values.items() if getattr(portfolio, name) != value}

    if not (changed or added or removed):
        return False

    old = {name: getattr(portfolio, name) for name in changed}

    with db.session.begin_nested():
        for name, value in changed.items():
            setattr(portfolio, name, value)

        _flush_name()

    _link(portfolio, added)
    db.session.execute(
        delete(PortafolioProyecto)
        .where(
            PortafolioProyecto.portafolio_id == portfolio.id,
            PortafolioProyecto.proyecto_id.in_(removed),
        )
        .execution_options(synchronize_session=False)
    )
    _touch(portfolio, actor)

    if removed:
        old["proyectos_quitados"] = _names(removed, options)

    if added:
        changed["proyectos_agregados"] = _names(added, options)

    _audit(
        AuditAction.PORTAFOLIO_MODIFICADO, portfolio, actor, old=old or None, new=changed or None
    )

    return True


def set_portfolio_archived(portfolio: Portafolio, archived: bool, *, actor: User) -> bool:
    """Archiva o restaura. `False` si ya estaba así."""
    _lock(portfolio)

    if portfolio.activo is not archived:
        return False

    try:
        with db.session.begin_nested():
            portfolio.activo = not archived
            _flush_name()
    except ProjectDataError as error:
        raise ProjectRuleError(
            f"No se puede restaurar: ya hay otro portafolio llamado «{portfolio.nombre}»."
        ) from error

    _touch(portfolio, actor)
    _audit(
        AuditAction.PORTAFOLIO_ARCHIVADO if archived else AuditAction.PORTAFOLIO_RESTAURADO,
        portfolio,
        actor,
    )

    return True


# --- Piezas comunes --------------------------------------------------------------------------


def clean_portfolio(raw: dict) -> dict:
    problems: dict[str, str] = {}
    name = single_line(raw.get("nombre"))
    description = normalize_newlines(raw.get("descripcion") or "") or None

    if name is None:
        problems["nombre"] = "Escribe el nombre del portafolio."
    elif len(name) > MAX_PORTFOLIO_NAME_LENGTH:
        problems["nombre"] = f"Máximo {MAX_PORTFOLIO_NAME_LENGTH} caracteres."

    if description is not None and len(description) > MAX_PORTFOLIO_DESCRIPTION_LENGTH:
        problems["descripcion"] = f"Máximo {MAX_PORTFOLIO_DESCRIPTION_LENGTH} caracteres."

    if problems:
        raise ProjectDataError(problems)

    return {"nombre": name, "descripcion": description}


def _linked(portfolio: Portafolio):
    return db.select(PortafolioProyecto.proyecto_id).where(
        PortafolioProyecto.portafolio_id == portfolio.id
    )


def _lock_projects(project_ids: set[int]) -> None:
    """Bloquea los que se van a agregar, siempre en el mismo orden: eliminar uno espera, o ya
    ocurrió y entonces no estará entre las opciones."""
    if project_ids:
        db.session.execute(
            db.select(Proyecto.id)
            .where(Proyecto.id.in_(project_ids))
            .order_by(Proyecto.id)
            .with_for_update(key_share=True)
        )


def _check_projects(chosen: set[int], options: dict[int, str]) -> None:
    if not chosen <= options.keys():
        raise ProjectDataError(
            {"proyectos": "Uno de los proyectos ya no se puede agregar. Revisa la lista."}
        )


def _link(portfolio: Portafolio, project_ids: set[int]) -> None:
    db.session.add_all(
        PortafolioProyecto(portafolio_id=portfolio.id, proyecto_id=project_id)
        for project_id in sorted(project_ids)
    )
    db.session.flush()
    db.session.expire(portfolio, ["proyectos"])


def _names(project_ids: set[int], options: dict[int, str]) -> list[str]:
    return [name for project_id, name in options.items() if project_id in project_ids]


def _lock(portfolio: Portafolio) -> None:
    db.session.refresh(portfolio, with_for_update=True)


def _flush_name() -> None:
    flush_unique(
        "uq_portafolios_nombre_lower", {"nombre": "Ya hay un portafolio con ese nombre."}
    )


def _touch(portfolio: Portafolio, actor: User) -> None:
    portfolio.version += 1
    portfolio.mark_modified(actor)
    db.session.flush()


def _audit(action: AuditAction, portfolio: Portafolio, actor: User, *, old=None, new=None) -> None:
    record_admin_event(
        action,
        actor=actor,
        entity_type=ENTITY,
        entity_id=portfolio.id,
        detail=portfolio.nombre,
        old_value=old,
        new_value=new,
    )
