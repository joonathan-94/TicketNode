"""Las líneas base de un proyecto: guardarlas y compararlas (EVO-26; docs/06, RN-207).

La **desviación** es cuántos días laborales después (o antes) termina hoy una tarea respecto de la
línea base. Se calcula al mostrarla: no se guarda nada que pueda quedar desfasado. Nada hace commit.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date

from sqlalchemy.orm import joinedload

from ..cleaning import single_line
from ..extensions import db
from ..models import (
    EstadoTareaProyecto,
    LineaBase,
    LineaBaseTarea,
    ProjectEvent,
    Proyecto,
    Tarea,
    TaskCategory,
    User,
)
from ..models.linea_base import MAX_BASELINE_NOTE_LENGTH, MAX_BASELINES
from ..tasks.progress import TaskNode
from ..tasks.workdays import ONE_DAY, Workdays
from .base import ProjectDataError, ProjectRuleError, lock_editable
from .history import record_event

# --- Guardar ---------------------------------------------------------------------------------


def save_baseline(project: Proyecto, note: str | None, *, actor: User) -> LineaBase:
    """Guarda las fechas actuales de todas las tareas que no están canceladas."""
    note = single_line(note)

    if note and len(note) > MAX_BASELINE_NOTE_LENGTH:
        raise ProjectDataError({"nota": f"Máximo {MAX_BASELINE_NOTE_LENGTH} caracteres."})

    lock_editable(project)
    number = _last_number(project) + 1

    if number > MAX_BASELINES:
        raise ProjectRuleError(
            f"El proyecto ya tiene {MAX_BASELINES} líneas base, que es el máximo."
        )

    baseline = LineaBase(
        proyecto_id=project.id,
        numero=number,
        nota=note,
        fecha_inicio=project.fecha_inicio,
        fecha_fin=project.fecha_fin,
        usuario_id=actor.id,
    )
    db.session.add(baseline)
    db.session.flush()

    # En la base, sin traer las tareas: un proyecto puede tener miles.
    db.session.execute(
        db.insert(LineaBaseTarea).from_select(
            ["linea_base_id", "tarea_id", "proyecto_id", "fecha_inicio", "fecha_fin"],
            db.select(
                db.literal(baseline.id),
                Tarea.id,
                Tarea.proyecto_id,
                Tarea.fecha_inicio,
                Tarea.fecha_fin,
            )
            .join(EstadoTareaProyecto, EstadoTareaProyecto.id == Tarea.estado_id)
            .where(
                Tarea.proyecto_id == project.id,
                EstadoTareaProyecto.categoria != TaskCategory.CANCELADA,
            ),
        )
    )

    if not _has_dates(baseline):
        raise ProjectRuleError(
            "Ninguna tarea tiene fechas todavía: no hay nada que guardar en una línea base."
        )

    record_event(
        ProjectEvent.LINEA_BASE_GUARDADA,
        project=project,
        actor=actor,
        new={"linea_base": str(number)} | ({"nota": note} if note else {}),
    )

    return baseline


def _last_number(project: Proyecto) -> int:
    return (
        db.session.scalar(
            db.select(db.func.max(LineaBase.numero)).where(LineaBase.proyecto_id == project.id)
        )
        or 0
    )


def _has_dates(baseline: LineaBase) -> bool:
    return db.session.scalar(
        db.select(
            db.exists().where(
                LineaBaseTarea.linea_base_id == baseline.id,
                db.func.num_nonnulls(LineaBaseTarea.fecha_inicio, LineaBaseTarea.fecha_fin) > 0,
            )
        )
    )


def list_baselines(project: Proyecto) -> list[LineaBase]:
    """La más nueva primero."""
    return list(
        db.session.scalars(
            db.select(LineaBase)
            .where(LineaBase.proyecto_id == project.id)
            .options(joinedload(LineaBase.usuario))
            .order_by(LineaBase.numero.desc())
        )
    )


# --- Comparar --------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Drift:
    """Una tarea frente a la línea base."""

    # Las fechas que tenía. Un hito, o una con una sola fecha, puede no tener la otra.
    start: date | None
    end: date | None
    # Los días laborales que se corrió su término; negativo si se adelantó. None si no se puede
    # saber: le faltaban fechas, le faltan ahora o se canceló.
    days: int | None

    @property
    def text(self) -> str:
        return "" if self.days is None else drift_text(self.days)

    @property
    def short(self) -> str:
        """Lo mismo para una columna angosta, siempre junto al texto completo."""
        if self.days is None:
            return "—"

        return "=" if self.days == 0 else f"{'+' if self.days > 0 else '−'}{abs(self.days)}"


def drift_text(days: int) -> str:
    if days == 0:
        return "sin desviación"

    count = abs(days)

    return f"{count} {'día' if count == 1 else 'días'} {'después' if days > 0 else 'antes'}"


@dataclass(frozen=True)
class Comparison:
    """El proyecto entero frente a una línea base, con o sin filtros."""

    baseline: LineaBase
    drifts: dict[int, Drift]
    # El último día de todas las tareas, entonces y ahora.
    end_before: date | None
    end_after: date | None
    end_days: int | None
    # Cuántas terminan después, cuántas antes y cuántas no estaban. Sin las que calculan sus
    # fechas con sus subtareas: contarían dos veces lo mismo.
    later: int
    earlier: int
    added: int

    @property
    def end_text(self) -> str:
        return "" if self.end_days is None else drift_text(self.end_days)


def compare(baseline: LineaBase, nodes: Iterable[TaskNode], workdays: Workdays) -> Comparison:
    saved = {
        task_id: (start, end)
        for task_id, start, end in db.session.execute(
            db.select(
                LineaBaseTarea.tarea_id, LineaBaseTarea.fecha_inicio, LineaBaseTarea.fecha_fin
            ).where(LineaBaseTarea.linea_base_id == baseline.id)
        )
    }
    drifts = {}
    later = earlier = added = 0
    nodes = list(nodes)

    for node in nodes:
        cancelled = node.category == TaskCategory.CANCELADA
        now = (None, None) if cancelled else (node.start, node.end)

        if node.id in saved:
            drifts[node.id] = drift = _drift(saved[node.id], now, workdays)

            if drift.days and not node.dates_calculated:
                later += drift.days > 0
                earlier += drift.days < 0
        elif not cancelled:
            added += 1

    end_before = max((end for _start, end in saved.values() if end), default=None)
    end_after = last_day(nodes)

    return Comparison(
        baseline,
        drifts,
        end_before,
        end_after,
        days_between_ends(end_before, end_after, workdays),
        later,
        earlier,
        added,
    )


def _drift(saved, now, workdays: Workdays) -> Drift:
    """Por el término; si falta en una de las dos, por el inicio."""
    days = days_between_ends(saved[1], now[1], workdays)

    if days is None:
        days = days_between_ends(saved[0], now[0], workdays)

    return Drift(*saved, days)


def last_day(nodes: Iterable[TaskNode]) -> date | None:
    """El último día de todas las tareas, sin las canceladas."""
    return max(
        (node.end for node in nodes if node.end and node.category != TaskCategory.CANCELADA),
        default=None,
    )


def saved_ends(projects: Iterable[Proyecto]) -> dict[int, date]:
    """El último día que tenía cada proyecto en su última línea base, por id. Solo los que tienen
    una con alguna fecha de término."""
    latest = (
        db.select(db.func.max(LineaBase.id))
        .where(LineaBase.proyecto_id.in_([project.id for project in projects]))
        .group_by(LineaBase.proyecto_id)
    )

    return dict(
        db.session.execute(
            db.select(LineaBaseTarea.proyecto_id, db.func.max(LineaBaseTarea.fecha_fin))
            .where(
                LineaBaseTarea.linea_base_id.in_(latest), LineaBaseTarea.fecha_fin.is_not(None)
            )
            .group_by(LineaBaseTarea.proyecto_id)
        ).all()
    )


def days_between_ends(before: date | None, after: date | None, workdays: Workdays) -> int | None:
    if before is None or after is None:
        return None

    # De un final de día a otro: del viernes al lunes hay un día laboral.
    return workdays.between(before + ONE_DAY, after + ONE_DAY)


@dataclass(frozen=True)
class TaskBaseline:
    baseline: LineaBase
    # None si la tarea no estaba.
    drift: Drift | None


def latest_for(task: Tarea, workdays: Workdays) -> TaskBaseline | None:
    """La tarea frente a la última línea base de su proyecto. None si no hay ninguna."""
    row = db.session.execute(
        db.select(LineaBase, LineaBaseTarea)
        .outerjoin(
            LineaBaseTarea,
            db.and_(
                LineaBaseTarea.linea_base_id == LineaBase.id, LineaBaseTarea.tarea_id == task.id
            ),
        )
        .where(LineaBase.proyecto_id == task.proyecto_id)
        .order_by(LineaBase.numero.desc())
        .limit(1)
    ).first()

    if row is None:
        return None

    baseline, saved = row

    if saved is None:
        return TaskBaseline(baseline, None)

    now = (
        (None, None)
        if task.estado.categoria == TaskCategory.CANCELADA
        else (task.fecha_inicio, task.fecha_fin)
    )

    return TaskBaseline(
        baseline, _drift((saved.fecha_inicio, saved.fecha_fin), now, workdays)
    )
