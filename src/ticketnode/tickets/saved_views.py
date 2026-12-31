"""Las vistas guardadas del listado de tickets (EVO-42; docs/06, RN-275).

Una vista guarda los filtros, la pestaña y el orden ya validados por el listado. Abrirla es abrir
su dirección, así que pasa por las mismas comprobaciones que cualquier otra. Son personales y no
quedan en el historial ni en la auditoría. Nada hace commit.
"""

from dataclasses import dataclass

from flask import url_for
from sqlalchemy import func

from ..cleaning import single_line
from ..extensions import db
from ..models import User, ViewKind, VistaGuardada
from ..models.vista_guardada import MAX_VIEW_NAME_LENGTH
from ..projects.base import ProjectDataError, ProjectRuleError, flush_unique

MAX_TICKET_VIEWS = 30
# El parámetro que dice qué vista está abierta (`vista` ya es la pestaña del listado).
CURRENT = "guardada"


@dataclass(frozen=True)
class ViewMenu:
    views: list[VistaGuardada]
    # La que está abierta y si lo que se ve ya no es lo guardado.
    current: VistaGuardada | None
    changed: bool


def own_views(user: User) -> list[VistaGuardada]:
    return list(
        db.session.scalars(
            _own(user).order_by(func.lower(VistaGuardada.nombre), VistaGuardada.id)
        )
    )


def _own(user: User):
    return db.select(VistaGuardada).where(
        VistaGuardada.proyecto_id.is_(None), VistaGuardada.usuario_id == user.id
    )


def get_view(user: User, view_id: int) -> VistaGuardada | None:
    """La de otra persona es como si no existiera."""
    return db.session.scalar(_own(user).where(VistaGuardada.id == view_id))


def load_menu(user: User, params: dict, current_id: int | None) -> ViewMenu:
    views = own_views(user)
    current = next((view for view in views if view.id == current_id), None)

    return ViewMenu(views, current, current is not None and current.parametros != params)


def saved_view_url(view: VistaGuardada) -> str:
    params = {name: values[0] for name, values in view.parametros.items()}

    return url_for("tickets.list_tickets_page", **params, **{CURRENT: view.id})


def save_view(user: User, name: str | None, params: dict) -> VistaGuardada:
    name = _clean_name(name)
    count = db.session.scalar(db.select(func.count()).select_from(_own(user).subquery()))

    if count >= MAX_TICKET_VIEWS:
        raise ProjectRuleError(
            f"Ya tienes {MAX_TICKET_VIEWS} vistas: elimina una para guardar otra."
        )

    view = VistaGuardada(
        usuario_id=user.id, nombre=name, vista=ViewKind.TICKETS.value, parametros=params
    )

    with db.session.begin_nested():
        db.session.add(view)
        _flush_name()

    return view


def rename_view(view: VistaGuardada, name: str | None) -> None:
    name = _clean_name(name)

    with db.session.begin_nested():
        view.nombre = name
        _flush_name()


def _clean_name(name: str | None) -> str:
    name = single_line(name)

    if name is None:
        raise ProjectDataError({"nombre": "Escribe un nombre para la vista."})

    if len(name) > MAX_VIEW_NAME_LENGTH:
        raise ProjectDataError({"nombre": f"Máximo {MAX_VIEW_NAME_LENGTH} caracteres."})

    return name


def _flush_name() -> None:
    flush_unique("uq_vistas_guardadas_tickets", {"nombre": "Ya tienes una vista con ese nombre."})
