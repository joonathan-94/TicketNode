"""Lo que muestra un portafolio: sus proyectos, su avance y su salud (docs/06, RN-240 y RN-241).

Cada persona ve solo los proyectos que ya podía ver, y las cifras se calculan con esos: por eso dos
personas pueden ver números distintos. La página dice cuántos quedan fuera, sin nombrarlos.
"""

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from functools import cached_property

from sqlalchemy import and_, false, func, true
from sqlalchemy.orm import joinedload, selectinload

from ..extensions import db
from ..models import (
    Portafolio,
    PortafolioProyecto,
    ProjectHealth,
    ProjectMethod,
    ProjectState,
    Proyecto,
    ProyectoMiembro,
    Tarea,
    TaskCategory,
)
from ..security import can_manage_portfolios, can_use_projects
from ..tasks.progress import ProjectProgress, progress_of
from ..tasks.queries import dated_milestones
from ..tasks.workdays import Workdays
from .baselines import last_day
from .health import Health, health_of
from .queries import visible_projects_condition

PAGE_SIZE = 12


@dataclass(frozen=True)
class PortfolioProject:
    project: Proyecto
    percent: int
    health: Health
    # Las fechas previstas y, donde faltan, las de sus tareas. None si nada tiene fecha.
    start: date | None
    end: date | None
    # Hasta cuándo se extiende si sigue abierto y se pasa de su término. None si no se pasa.
    until: date | None
    # Cuántos días laborales dura: lo que pesa en el avance del portafolio.
    weight: int
    # Los que tienen fecha. Si ya no está abierto, solo los cumplidos: los demás no llegarán.
    milestones: list[Tarea]

    @property
    def counts(self) -> bool:
        """Uno cancelado no cuenta, como una tarea cancelada; tampoco uno que se archivó sin
        terminar."""
        return self.project.estado != ProjectState.CANCELADO and (
            self.project.terminado or not self.project.archivado
        )

    @property
    def open(self) -> bool:
        return not self.project.solo_lectura

    @property
    def next_milestone(self) -> Tarea | None:
        """El primero sin cumplir, aunque ya haya vencido."""
        return next((task for task in self.milestones if not task.terminada), None)


@dataclass(frozen=True)
class PortfolioSummary:
    projects: list[PortfolioProject]
    # Cuántos tiene que esta persona no puede ver.
    hidden: int

    @cached_property
    def counted(self) -> list[PortfolioProject]:
        return [item for item in self.projects if item.counts]

    @property
    def percent(self) -> int:
        """El promedio de sus proyectos. Cada uno pesa según su duración, como las tareas en un
        proyecto (RN-194)."""
        total = sum(item.weight for item in self.counted)

        if not total:
            return 0

        value = sum(item.weight * item.percent for item in self.counted) / total

        # 99,6 % todavía no es 100 %.
        return 100 if value >= 100 else min(round(value), 99)

    @property
    def finished(self) -> int:
        return sum(item.project.estado == ProjectState.COMPLETADO for item in self.counted)

    @cached_property
    def levels(self) -> list[tuple[ProjectHealth, int]]:
        """Cuántos proyectos hay en cada nivel, desde el peor. Solo los que tienen alguno."""
        found = Counter(item.health.level for item in self.counted if item.health.level)

        return [(level, found[level]) for level in reversed(ProjectHealth) if found[level]]

    @property
    def end(self) -> date | None:
        """Cuándo termina el último de los que siguen abiertos."""
        return max(
            (item.until or item.end for item in self.counted if item.open and item.end),
            default=None,
        )

    def next_milestones(self, count: int) -> list[tuple[Proyecto, Tarea]]:
        """Los hitos sin cumplir más cercanos, con los vencidos primero."""
        pending = [
            (item.project, task)
            for item in self.counted
            for task in item.milestones
            if not task.terminada
        ]

        return sorted(pending, key=lambda pair: (pair[1].fecha_fin, pair[1].id))[:count]


# --- Quién ve qué ----------------------------------------------------------------------------


def _belongs():
    """Un proyecto personal no aparece en ningún portafolio."""
    return Proyecto.metodologia != ProjectMethod.PERSONAL.value


def visible_portfolios_condition(user):
    """Los portafolios que `user` puede ver: el equivalente de `can_view_portfolio`."""
    if can_manage_portfolios(user):
        return true()

    if not can_use_projects(user):
        return false()

    return and_(
        Portafolio.activo,
        db.exists()
        .where(
            PortafolioProyecto.portafolio_id == Portafolio.id,
            PortafolioProyecto.proyecto_id == Proyecto.id,
            _belongs(),
            visible_projects_condition(user),
        )
        .correlate(Portafolio),
    )


def list_portfolios(user, page: int, *, archived: bool = False):
    return db.paginate(
        db.select(Portafolio)
        .where(visible_portfolios_condition(user), Portafolio.activo.is_(not archived))
        .order_by(func.lower(Portafolio.nombre), Portafolio.id),
        page=page,
        per_page=PAGE_SIZE,
        max_per_page=PAGE_SIZE,
        error_out=False,
    )


def get_portfolio(portfolio_id: int) -> Portafolio | None:
    """Con lo que decide `can_view_portfolio`. No comprueba permisos."""
    return db.session.scalar(
        db.select(Portafolio)
        .where(Portafolio.id == portfolio_id)
        .options(selectinload(Portafolio.proyectos).selectinload(Proyecto.miembros_vigentes))
    )


def portfolios_of(project: Proyecto) -> list[Portafolio]:
    """Los portafolios en uso de los que forma parte: quien ve el proyecto puede ver todos."""
    if project.metodologia == ProjectMethod.PERSONAL:
        return []

    return list(
        db.session.scalars(
            db.select(Portafolio)
            .join(PortafolioProyecto, PortafolioProyecto.portafolio_id == Portafolio.id)
            .where(PortafolioProyecto.proyecto_id == project.id, Portafolio.activo)
            .order_by(func.lower(Portafolio.nombre), Portafolio.id)
        )
    )


# --- Sus cifras ------------------------------------------------------------------------------


def summaries_of(
    portfolios: Iterable[Portafolio], user, today: date
) -> dict[int, PortfolioSummary]:
    """Lo que `user` ve en cada portafolio, por su id. El número de consultas no depende de cuántos
    portafolios ni proyectos haya."""
    links: dict[int, list[int]] = {portfolio.id: [] for portfolio in portfolios}

    for portfolio_id, project_id in db.session.execute(
        db.select(PortafolioProyecto.portafolio_id, PortafolioProyecto.proyecto_id)
        .join(Proyecto, Proyecto.id == PortafolioProyecto.proyecto_id)
        .where(PortafolioProyecto.portafolio_id.in_(links), _belongs())
    ):
        links[portfolio_id].append(project_id)

    found = _load_projects({number for numbers in links.values() for number in numbers}, user, today)
    result = {}

    for portfolio_id, numbers in links.items():
        shown = [found[number] for number in numbers if number in found]
        shown.sort(key=_order)
        result[portfolio_id] = PortfolioSummary(shown, len(numbers) - len(shown))

    return result


def _order(item: PortfolioProject) -> tuple:
    """Por su inicio, como se lee una hoja de ruta; los que no tienen fechas, al final."""
    return item.start or date.max, item.end or date.max, item.project.id


def _load_projects(project_ids: set[int], user, today: date) -> dict[int, PortfolioProject]:
    projects = list(
        db.session.scalars(
            db.select(Proyecto)
            .where(Proyecto.id.in_(project_ids), visible_projects_condition(user))
            .options(
                joinedload(Proyecto.grupo),
                selectinload(Proyecto.miembros_vigentes).joinedload(ProyectoMiembro.usuario),
            )
        )
    )
    workdays = Workdays()
    progress = progress_of(projects, workdays)
    health = health_of(projects, progress, today, workdays)
    milestones = dated_milestones(projects)

    return {
        project.id: _shown(
            project,
            progress[project.id],
            health[project.id],
            milestones[project.id],
            today,
            workdays,
        )
        for project in projects
    }


def _shown(
    project: Proyecto,
    progress: ProjectProgress,
    health: Health,
    milestones: list[Tarea],
    today: date,
    workdays: Workdays,
) -> PortfolioProject:
    done = project.estado == ProjectState.COMPLETADO
    first, last = _first_day(progress), last_day(progress.nodes)
    start = project.fecha_inicio or first
    # De uno terminado interesa cuándo terminó de verdad.
    end = project.fecha_fin_real or project.fecha_fin or last
    start, end = start or end, end or start

    if start is not None and end < start:
        # Terminó antes de lo previsto, o sus tareas no calzan con sus fechas.
        start = min(project.fecha_inicio_real or end, end)

    until = None

    if end is not None and not project.solo_lectura:
        # Si ya pasó su término y sigue en curso, dura por lo menos hasta hoy.
        running = project.estado == ProjectState.EN_CURSO
        latest = max(end, last or end, today if running else end)
        until = latest if latest > end else None

    return PortfolioProject(
        project,
        100 if done else progress.percent,
        health,
        start,
        end,
        until,
        1 if start is None else max(workdays.length(start, end), 1),
        [task for task in milestones if task.terminada or not project.solo_lectura],
    )


def _first_day(progress: ProjectProgress) -> date | None:
    return min(
        (
            node.start or node.end
            for node in progress.nodes
            if (node.start or node.end) and node.category != TaskCategory.CANCELADA
        ),
        default=None,
    )
