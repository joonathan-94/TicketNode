"""Lo que conviene saber al asignar una tarea: si la persona estará ausente o ya tiene más trabajo que
horas (docs/06, RN-233). Informa y nunca impide asignar.

Las ausencias las conoce todo el personal, sin el motivo. La carga, solo quien puede ver la de esa
persona (`can_view_load_of`).
"""

from collections.abc import Collection, Iterable, Mapping
from datetime import date, timedelta

from flask import flash

from ..absences.queries import NOTICE_DAYS, periods_between
from ..formatting import format_number, local_day
from ..models import AwayPeriod, Tarea, User
from ..projects.base import full_name
from ..security import can_view_load_of, current_actor
from ..sla.periods import current_time
from .weekly import Level, PersonLoad, load_of, short_hours

# Con muchas personas a la vez, cuántos avisos se muestran.
MAX_NOTICES = 4

Span = tuple[date, date]


def task_span(task: Tarea | None, today: date) -> Span | None:
    """Los días que le quedan a una tarea, o `None` si no tiene fechas."""
    if task is None or (task.fecha_inicio is None and task.fecha_fin is None):
        return None

    return (
        max(task.fecha_inicio or task.fecha_fin, today),
        max(task.fecha_fin or task.fecha_inicio, today),
    )


def away_during(people: Collection[int], span: Span | None) -> dict[int, list[AwayPeriod]]:
    """Quiénes faltan en esos días o, sin ellos, en los próximos `NOTICE_DAYS`."""
    today = local_day(current_time())
    first, last = span or (today, today + timedelta(days=NOTICE_DAYS))

    return periods_between(people, first, last)


def with_absences(people: dict[int, str], task: Tarea | None = None) -> list[tuple[int, str]]:
    """Las opciones de un formulario, por id: a quien falta en las fechas de la tarea se le agrega
    cuándo."""
    away = away_during(people, task_span(task, local_day(current_time())))

    return [
        (person_id, f"{name} · ausente {away[person_id][0].text}" if person_id in away else name)
        for person_id, name in people.items()
    ]


def warn_assigned(task: Tarea, *, known: Collection[int] = ()) -> None:
    """Avisa sobre las personas a cargo de la tarea, salvo las de `known`, que ya la tenían."""
    people = [a.usuario for a in task.responsables_vigentes if a.usuario_id not in known]
    flash_notices({person: [task] for person in people})


def flash_notices(assigned: Mapping[User, Iterable[Tarea]]) -> None:
    """Lo que se le asigna a cada persona. De una tarea ya terminada no hay nada que avisar."""
    pending = {
        person: [task for task in tasks if not task.terminada]
        for person, tasks in assigned.items()
    }
    pending = {person: tasks for person, tasks in pending.items() if tasks}

    if pending:
        for text in assignment_notices(pending, current_actor()):
            flash(text, "warning")


def assignment_notices(assigned: Mapping[User, list[Tarea]], viewer: User) -> list[str]:
    """Qué decir después de darle esas tareas a cada persona. Las tareas ya están guardadas."""
    today = local_day(current_time())
    found = _absence_notices(assigned, today) + _load_notices(assigned, viewer, today)
    hidden = len(found) - MAX_NOTICES

    if hidden > 0:
        rest = "otro aviso" if hidden == 1 else f"otros {hidden} avisos"
        found[MAX_NOTICES:] = [f"Hay {rest}: míralos en la carga de trabajo."]

    return found


def _absence_notices(assigned, today: date) -> list[str]:
    spans = {
        person: [(task, task_span(task, today)) for task in tasks]
        for person, tasks in assigned.items()
    }
    soon = today + timedelta(days=NOTICE_DAYS)
    ends = [span[1] for rows in spans.values() for _task, span in rows if span]
    away = periods_between([person.id for person in spans], today, max([soon, *ends]))
    found = []

    for person, rows in spans.items():
        touched, periods = [], []

        for task, span in rows:
            hit = [
                period
                for period in away.get(person.id, [])
                if period.overlaps(AwayPeriod(*(span or (today, soon))))
            ]

            if hit:
                touched.append((task, span))
                periods += [period for period in hit if period not in periods]

        if not touched:
            continue

        text = f"{full_name(person)} tiene una ausencia " + " y otra ".join(p.text for p in periods)
        dated = [task for task, span in touched if span]

        if len(dated) == 1:
            text += f", en las fechas de {dated[0].codigo}"
        elif dated:
            text += f", en las fechas de {len(dated)} de estas tareas"

        found.append(f"{text}.")

    return found


def _load_notices(assigned, viewer: User, today: date) -> list[str]:
    people = [person for person in assigned if can_view_load_of(viewer, person)]

    return [
        text
        for load in load_of(people, viewer, today)
        if (text := _overload_text(load, {task.public_id for task in assigned[load.person]}))
    ]


def _overload_text(load: PersonLoad, numbers: set[int]) -> str | None:
    """Las semanas en que esas tareas se suman a más trabajo del que cabe. Una semana en que la
    persona no está ya la dice el aviso de su ausencia."""
    added = [task for task in load.visible_tasks if task.number in numbers and task.by_week]
    full = [
        week
        for position, week in enumerate(load.weeks)
        if week.level == Level.EXCEDIDA
        and any(task.by_week[position] for task in added)
    ]

    if not full:
        return None

    first = full[0]
    text = (
        f"{full_name(load.person)} queda con {short_hours(first.total)} horas estimadas de "
        f"{short_hours(first.available)} disponibles la semana del {first.week.monday:%d-%m-%Y}"
    )
    rest = len(full) - 1

    if rest:
        text += f" y con demasiadas en {format_number(rest)} más"

    return f"{text}."
