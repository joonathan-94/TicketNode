"""Carga de los portafolios de demostración (solo desarrollo).

La llama `seed-demo-projects`. Un portafolio se reconoce por su nombre, también si alguien lo archivó:
volver a ejecutarla no lo duplica ni lo cambia.
"""

from dataclasses import dataclass

from sqlalchemy import func

from ..extensions import db
from ..models import (
    Portafolio,
    PortafolioProyecto,
    ProjectMethod,
    Proyecto,
    User,
)
from ..projects.portfolios import create_portfolio, project_options
from .demo_projects_data import INVENTORY, NETWORK, PORTAL, RENEWAL


@dataclass(frozen=True)
class DemoPortfolio:
    name: str
    description: str
    projects: tuple[str, ...]


DEMO_PORTFOLIOS = (
    DemoPortfolio(
        "Modernización de las sucursales",
        "Equipos, red y sistemas al día en Lo Marcoleta y Manuel Antonio Matta, sin detener la "
        "atención.",
        (RENEWAL.name, NETWORK.name, INVENTORY.name),
    ),
    # El portal es de un equipo en el que no está la Supervisora: ve que hay uno más, no cuál.
    DemoPortfolio(
        "Menos papel y planillas",
        "Pasar a un sistema lo que hoy se lleva en papel o en una planilla.",
        (INVENTORY.name, PORTAL.name),
    ),
)


def seed_demo_portfolios(author: User) -> int:
    """Crea los que falten con los proyectos de la demostración que existan; devuelve cuántos. No
    hace commit."""
    existing = set(db.session.scalars(db.select(func.lower(Portafolio.nombre))))
    added = 0

    for item in DEMO_PORTFOLIOS:
        projects = set(
            db.session.scalars(
                db.select(Proyecto.id).where(
                    Proyecto.nombre.in_(item.projects),
                    Proyecto.metodologia != ProjectMethod.PERSONAL.value,
                )
            )
        )

        if item.name.lower() in existing or not projects:
            continue

        own = projects & project_options(author).keys()
        portfolio = create_portfolio(
            {"nombre": item.name, "descripcion": item.description}, own, actor=author
        )
        # Los demás los habría agregado un Administrador, que ve todos.
        db.session.add_all(
            PortafolioProyecto(portafolio_id=portfolio.id, proyecto_id=project_id)
            for project_id in sorted(projects - own)
        )
        added += 1

    db.session.flush()

    return added
