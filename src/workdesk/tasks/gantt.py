"""El Gantt de un proyecto (EVO-26; docs/06, RN-206).

Son las filas de la Lista con sus días laborales y lo que espera cada una. La página las escribe en
una tabla, que es lo que se ve sin JavaScript, y `projects/gantt.js` dibuja las barras y las flechas
leyendo esa misma tabla: no hay una segunda fuente de datos.
"""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date

from ..models import LineaBase, Proyecto, Tarea, TaskCategory, User
from ..projects.baselines import Comparison, Drift, compare, list_baselines
from ..security import can_manage_project
from .dependencies import CHOICES, WaitRow, waits_of
from .reschedule import DaysOff, days_off
from .scheduling import load_schedule
from .views import ListRow, TaskFilters, TaskList, task_list
from .workdays import Workdays


@dataclass(frozen=True)
class GanttRow:
    item: ListRow
    # Los días en que se dibuja: con una sola fecha, ese día. None si no tiene ninguna.
    start: date | None
    end: date | None
    # Cuántos días laborales dura. None en un hito y si le falta una fecha.
    days: int | None
    late: bool
    waits: list[WaitRow]
    # Los días laborales que puede atrasarse sin mover el término del proyecto. None si no cuenta.
    slack: int | None
    # Frente a la línea base con la que se compara. None si no estaba en ella o no se compara.
    drift: Drift | None

    @property
    def task(self) -> Tarea:
        return self.item.task

    @property
    def fixed(self) -> bool:
        """Con subtareas sus fechas se calculan: no hay nada que fijar."""
        return self.task.fecha_fija and not self.item.has_children

    @property
    def one_date(self) -> str | None:
        """La única fecha que tiene, si le falta la otra: se dibuja distinto, porque no se sabe
        cuánto dura."""
        if self.task.es_hito or self.start is None or self.days is not None:
            return None

        return "inicio" if self.task.fecha_inicio else "fin"

    @property
    def stage(self) -> str | None:
        """En qué va, si eso cambia lo que puede moverla (`schedule.py`)."""
        return {
            TaskCategory.EN_CURSO: "empezada",
            TaskCategory.HECHA: "hecha",
            TaskCategory.CANCELADA: "cancelada",
        }.get(self.task.estado.categoria)


@dataclass(frozen=True)
class GanttChart:
    tasks: TaskList
    rows: list[GanttRow]
    # Para sombrear los días que no se trabajan. El lunes es 0.
    weekdays: list[int]
    holidays: list[date]
    # Las dependencias por las que pasa la ruta crítica, el término del proyecto y cuántas de las
    # tareas que se ven no pueden atrasarse.
    critical_links: set[int]
    end: date | None
    # Las formas de unir dos tareas.
    link_choices: list[tuple[str, str]]
    # Las líneas base del proyecto y la comparación con la elegida.
    baselines: list[LineaBase]
    comparison: Comparison | None
    # Si puede guardar una línea base o reprogramar: gestiona el proyecto y este se puede cambiar.
    can_manage: bool
    # Las tareas que quedaron en un día no laboral.
    days_off: DaysOff | None

    @property
    def critical_count(self) -> int:
        return sum(row.slack == 0 for row in self.rows)

    @property
    def can_move(self) -> bool:
        """Si puede mover alguna de las que se ven."""
        return any(row.item.can_date for row in self.rows)

    @property
    def dated(self) -> bool:
        return any(row.start for row in self.rows)


def load_gantt(
    project: Proyecto,
    filters: TaskFilters,
    *,
    user: User,
    today: date,
    editable: bool,
    baseline_number: int | None = None,
) -> GanttChart:
    workdays = Workdays()
    tasks = task_list(
        project, filters, user=user, today=today, editable=editable, workdays=workdays
    )
    waits = defaultdict(list)

    for wait in waits_of([row.task.id for row in tasks.rows], workdays):
        waits[wait.dependency.sucesora_id].append(wait)

    schedule = load_schedule(project, workdays, tasks.progress)
    baselines = list_baselines(project)
    chosen = next((each for each in baselines if each.numero == baseline_number), None)
    comparison = chosen and compare(chosen, tasks.progress.nodes, workdays)
    drifts = comparison.drifts if comparison else {}

    return GanttChart(
        tasks,
        [
            _row(
                row,
                waits[row.task.id],
                schedule.slack(row.task.id),
                drifts.get(row.task.id),
                workdays,
                today,
            )
            for row in tasks.rows
        ],
        workdays.weekdays,
        workdays.holidays,
        schedule.critical_links,
        schedule.end(),
        CHOICES,
        baselines,
        comparison,
        editable and can_manage_project(user, project),
        days_off(project, tasks.progress.nodes, workdays),
    )


def _row(
    item: ListRow,
    waits: list[WaitRow],
    slack: int | None,
    drift: Drift | None,
    workdays: Workdays,
    today: date,
) -> GanttRow:
    task = item.task
    start, end = task.fecha_inicio, task.fecha_fin
    whole = start is not None and end is not None and not task.es_hito

    return GanttRow(
        item,
        # Un hito es el final de su día.
        start=end if task.es_hito else start or end,
        end=end or start,
        days=workdays.length(start, end) if whole else None,
        late=end is not None and end < today and not task.terminada,
        waits=waits,
        slack=slack,
        drift=drift,
    )
