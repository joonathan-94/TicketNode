"""El buscador superior (EVO-40): tickets, artículos, tareas y activos, por grupos (RN-273).

Cada grupo sale de la consulta de su propio módulo, así que muestra exactamente lo que la
persona puede ver allí.
"""

from dataclasses import dataclass

from .. import settings
from ..assets.queries import AssetFilters, list_assets
from ..configuration import value_of
from ..extensions import db
from ..knowledge.queries import search_articles
from ..models import Proyecto, Tarea
from ..projects.queries import visible_projects_condition
from ..security import can_manage_assets, can_use_projects
from ..tasks.views import text_condition, text_relevance
from ..tickets.queries import SORT_RELEVANCE, TAB_ALL, TicketFilters, list_tickets

# Cuántos resultados muestra cada grupo; el resto está en el listado de su módulo.
PER_GROUP = 5
# Las tareas no tienen un listado de todos los proyectos: se muestran algunas más.
TASK_LIMIT = 10


@dataclass(frozen=True)
class Group:
    items: list
    total: int


def search_everything(user, query: str) -> dict[str, Group]:
    """Los grupos que `user` puede consultar, cada uno con sus primeros resultados."""
    tickets = list_tickets(
        user,
        TicketFilters(query_text=query),
        tab=TAB_ALL,
        sort=SORT_RELEVANCE,
        per_page=PER_GROUP,
    )
    articles = search_articles(user, query, per_page=PER_GROUP)
    groups = {
        "tickets": Group(tickets.items, tickets.total),
        "articles": Group(articles.items, articles.total),
    }

    if can_use_projects(user) and value_of(settings.PROJECTS_ENABLED):
        groups["tasks"] = _tasks(user, query)

    if can_manage_assets(user):
        assets = list_assets(AssetFilters(text=query), per_page=PER_GROUP)
        groups["assets"] = Group(assets.items, assets.total)

    return groups


def _tasks(user, query: str) -> Group:
    """Las tareas de los proyectos visibles, las que más coinciden primero."""
    statement = (
        db.select(Tarea, Proyecto.nombre)
        .join(Proyecto, Proyecto.id == Tarea.proyecto_id)
        .where(Tarea.activo.is_(True), visible_projects_condition(user), text_condition(query))
    )
    total = db.session.scalar(db.select(db.func.count()).select_from(statement.subquery()))
    rows = db.session.execute(
        statement.order_by(text_relevance(query).desc(), Tarea.id.desc()).limit(TASK_LIMIT)
    ).all()

    return Group(rows, total)
