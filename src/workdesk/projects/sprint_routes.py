"""El backlog de un proyecto Scrum, sus sprints y sus métricas (docs/06, RN-210 a RN-215).

Los ve quien ve el proyecto y los administra quien lo gestiona. En un proyecto con otra forma de
trabajo estas páginas no existen.
"""

from flask import abort, flash, redirect, render_template, request, url_for

from ..extensions import db
from ..formatting import format_number
from ..models.sprint import MAX_SPRINT_GOAL_LENGTH, MAX_SPRINT_NAME_LENGTH, Sprint
from ..models.tarea import MAX_TASK_TITLE_LENGTH
from ..query_params import parse_date
from ..security import current_actor
from ..sla.periods import current_time
from ..tasks.backlog import load_backlog, sprint_tasks
from ..tasks.sprints import BACKLOG
from ..tasks.views import ALL, DUE_LABELS, read_filters
from ..tasks.workdays import Workdays
from . import bp
from .access import managed_project, return_url, staff_only, visible_project
from .availability import team_availability
from .base import ProjectDataError, ProjectRuleError, count_tasks, full_name
from .forms import SprintForm
from .labels import active_labels
from .queries import latest_event_id
from .routes import confirm_operation, page_context
from .sprint_charts import day_name, done_chart, left_chart, short, velocity_chart
from .sprint_metrics import outlook, sprint_progress, velocity_of
from .sprints import (
    close_sprint,
    create_sprint,
    discard_sprint,
    get_sprint,
    list_sprints,
    open_sprints,
    sprint_load,
    start_blocker,
    start_sprint,
    suggested_data,
    unfinished_tasks,
    update_sprint,
)
from .view_routes import label_options, people_options


@bp.get("/<int:public_id>/backlog")
@staff_only
def backlog_page(public_id: int):
    project = _scrum(visible_project(public_id))
    context = page_context(project)
    filters = read_filters(project)
    # Antes de leer las tareas: lo que cambie mientras tanto se avisará.
    latest_event = latest_event_id(project)
    editable = not project.solo_lectura
    view = load_backlog(
        project,
        filters,
        user=current_actor(),
        today=context["today"],
        editable=editable,
        show_all=ALL in request.args,
    )

    return render_template(
        "projects/backlog.html",
        **context,
        filters=filters,
        latest_event=latest_event,
        here=request.full_path.rstrip("?"),
        people=people_options(project),
        labels=label_options(active_labels(project)),
        due_labels=DUE_LABELS,
        view=view,
        velocity=velocity_of(view.closed),
        # Ordenar, y crear y mover los sprints.
        can_plan=editable and context["can_manage"],
        workdays=Workdays(),
        params={k: v for k, v in request.args.items() if k in ("q", "responsable", "fecha", "etiqueta")},
        all_tasks=ALL,
        max_title=MAX_TASK_TITLE_LENGTH,
    )


@bp.get("/<int:public_id>/sprints/<int:number>")
@staff_only
def sprint_page(public_id: int, number: int):
    project = _scrum(visible_project(public_id))
    sprint = _sprint_or_404(project, number)
    context = page_context(project)
    tasks, unfinished = sprint_tasks(sprint)
    workdays = Workdays()

    return render_template(
        "projects/sprint.html",
        **context,
        **_progress(sprint, workdays),
        sprint=sprint,
        load=sprint_load(sprint),
        tasks=tasks,
        unfinished=unfinished,
        workdays=workdays,
        availability=(
            team_availability(project, sprint.fecha_inicio, sprint.fecha_fin, workdays)
            if sprint.abierto
            else None
        ),
        can_plan=context["can_manage"] and not project.solo_lectura,
    )


def _progress(sprint, workdays: Workdays) -> dict:
    """Lo que necesitan los gráficos del avance de un sprint."""
    progress = (
        None
        if sprint is None
        else sprint_progress(sprint, now=current_time(), workdays=workdays)
    )

    return {
        "progress": progress,
        "charts": None if progress is None else (left_chart(progress), done_chart(progress)),
        "day_name": day_name,
        "short": short,
    }


@bp.get("/<int:public_id>/metrics")
@staff_only
def metrics_page(public_id: int):
    project = _scrum(visible_project(public_id))
    sprints = list_sprints(project)
    sprint = next((s for s in sprints if s.activo), None)
    velocity = velocity_of(s for s in sprints if not s.abierto)
    pending = outlook(project)

    return render_template(
        "projects/metrics.html",
        **page_context(project),
        **_progress(sprint, Workdays()),
        sprint=sprint,
        velocity=velocity,
        velocity_chart=velocity_chart(velocity) if velocity.sprints else None,
        pending=pending,
        sprints_left=pending.sprints_left(velocity),
    )


@bp.route("/<int:public_id>/sprints/new", methods=["GET", "POST"])
@staff_only
def sprint_new(public_id: int):
    project = _scrum(managed_project(public_id))

    return _form_page(
        project,
        SprintForm(data=suggested_data(project) if request.method == "GET" else None),
        lambda form: create_sprint(project, form.raw(), actor=current_actor()).nombre
        + " creado. Agrégale tareas del backlog.",
    )


@bp.route("/<int:public_id>/sprints/<int:number>/edit", methods=["GET", "POST"])
@staff_only
def sprint_edit(public_id: int, number: int):
    project = _scrum(managed_project(public_id))
    sprint = _sprint_or_404(project, number)
    form = SprintForm(obj=sprint)

    if request.method == "GET":
        if not sprint.abierto:
            flash(f"{sprint.nombre} ya terminó: no se puede cambiar.", "error")

            return redirect(_back(project))

        form.capacidad.data = (
            "" if sprint.capacidad is None else format_number(sprint.capacidad)
        )

    def save(form) -> str:
        changed = update_sprint(
            sprint, form.raw(), actor=current_actor(), expected_version=form.version.data
        )

        return f"{sprint.nombre} fue actualizado." if changed else "No había cambios que guardar."

    return _form_page(project, form, save, sprint)


def _form_page(project, form: SprintForm, save, sprint=None):
    if form.validate_on_submit():
        try:
            message = save(form)
            db.session.commit()
        except ProjectDataError as error:
            db.session.rollback()
            form.add_problems(error)
        except ProjectRuleError as error:
            return _stop(project, error)
        else:
            flash(message, "success")

            return redirect(_back(project))

    return render_template(
        "projects/sprint_form.html",
        project=project,
        sprint=sprint,
        form=form,
        velocity=velocity_of(s for s in list_sprints(project) if not s.abierto),
        # Con las fechas que se ven en el formulario.
        availability=team_availability(
            project,
            parse_date(str(form.fecha_inicio.data or "")),
            parse_date(str(form.fecha_fin.data or "")),
            Workdays(),
        ),
        back=_back(project),
        max_name=MAX_SPRINT_NAME_LENGTH,
        max_goal=MAX_SPRINT_GOAL_LENGTH,
    )


# --- Iniciar, cerrar y descartar -------------------------------------------------------------


@bp.route("/<int:public_id>/sprints/<int:number>/start", methods=["GET", "POST"])
@staff_only
def sprint_start(public_id: int, number: int):
    project = _scrum(managed_project(public_id))
    sprint = _sprint_or_404(project, number)
    load = sprint_load(sprint)
    blocker = start_blocker(sprint, load)

    # Al confirmar lo vuelve a comprobar el servicio, con el proyecto bloqueado.
    if request.method == "GET" and blocker is not None:
        flash(blocker, "error")

        return redirect(_back(project))

    def operation(_form) -> str:
        start_sprint(sprint, actor=current_actor())

        return f"{sprint.nombre} está en curso."

    return _confirm(
        project,
        operation,
        heading=f"Iniciar {sprint.nombre}",
        message=(
            f"Se comprometen {count_tasks(load.tasks)}, {_points(load.amount)}"
            + (
                f", del {sprint.fecha_inicio:%d-%m-%Y} al {sprint.fecha_fin:%d-%m-%Y}."
                if sprint.fecha_inicio
                else "."
            )
        ),
        warnings=_start_warnings(sprint, load),
        button="Iniciar sprint",
    )


def _start_warnings(sprint, load) -> list[str]:
    """Lo que conviene revisar antes. Avisa, no lo impide."""
    found = []
    excess = load.excess(sprint)

    if excess is not None:
        found.append(
            f"Supera la capacidad del equipo en {_points(excess)} "
            f"(caben {format_number(sprint.capacidad)})."
        )

    if load.unestimated:
        found.append(
            f"{count_tasks(load.unestimated).capitalize()} sin estimar: no "
            f"{'suma' if load.unestimated == 1 else 'suman'} al total."
        )

    availability = team_availability(
        sprint.proyecto, sprint.fecha_inicio, sprint.fecha_fin, Workdays()
    )

    if availability is not None:
        found += [
            f"{full_name(member.person)} tiene una ausencia {member.text}."
            for member in availability.away
        ]

    return found


@bp.route("/<int:public_id>/sprints/<int:number>/close", methods=["GET", "POST"])
@staff_only
def sprint_close(public_id: int, number: int):
    project = _scrum(managed_project(public_id))
    sprint = _sprint_or_404(project, number)

    if request.method == "GET" and not sprint.activo:
        flash(f"{sprint.nombre} no está activo: no se puede cerrar.", "error")

        return redirect(_back(project))

    load = sprint_load(sprint)
    pending = unfinished_tasks(sprint)
    planned = [other for other in open_sprints(project) if other.id != sprint.id]
    choice = None

    if pending:
        choice = {
            "label": "¿A dónde pasa lo que quedó sin terminar?",
            "options": [(other.id, other.nombre) for other in planned] + [(0, BACKLOG)],
            "names": [f"{task.codigo} {task.titulo}" for task in pending],
            # Lo habitual es seguir con ello en el que viene.
            "suggested": planned[0].id if planned else 0,
        }

    def operation(form) -> str:
        moved = close_sprint(sprint, form.destino.data, actor=current_actor())

        if not moved:
            return f"{sprint.nombre} quedó cerrado."

        # Se lee otra vez: las opciones son de antes de bloquear el proyecto.
        where = db.session.get(Sprint, form.destino.data).nombre if form.destino.data else BACKLOG

        return (
            f"{sprint.nombre} quedó cerrado. {count_tasks(moved).capitalize()} "
            f"{'pasó' if moved == 1 else 'pasaron'} a «{where}»."
        )

    return _confirm(
        project,
        operation,
        heading=f"Cerrar {sprint.nombre}",
        message=(
            f"Terminado: {load.done} de {count_tasks(load.tasks)}, "
            f"{format_number(load.done_amount)} de {_points(load.amount)}. "
            + (
                f"{count_tasks(len(pending)).capitalize()} sin terminar:"
                if pending
                else "No quedó nada pendiente."
            )
        ),
        button="Cerrar sprint",
        choice=choice,
    )


@bp.route("/<int:public_id>/sprints/<int:number>/discard", methods=["GET", "POST"])
@staff_only
def sprint_discard(public_id: int, number: int):
    project = _scrum(managed_project(public_id))
    sprint = _sprint_or_404(project, number)

    if request.method == "GET" and not sprint.planificado:
        flash(f"{sprint.nombre} ya empezó: no se puede descartar.", "error")

        return redirect(_back(project))

    def operation(_form) -> str:
        discard_sprint(sprint, actor=current_actor())

        return f"{sprint.nombre} fue descartado."

    return _confirm(
        project,
        operation,
        heading=f"Descartar {sprint.nombre}",
        message="El sprint desaparece del plan y sus tareas vuelven al backlog.",
        button="Descartar",
        danger=True,
    )


def _confirm(project, operation, **texts):
    return confirm_operation(project, operation, back=_back(project), **texts)


# --- Piezas comunes --------------------------------------------------------------------------


def _scrum(project):
    if not project.usa_sprints:
        abort(404)

    return project


def _sprint_or_404(project, number: int):
    sprint = get_sprint(project, number)

    if sprint is None:
        abort(404)

    return sprint


def _back(project) -> str:
    return return_url(project) or url_for("projects.backlog_page", public_id=project.public_id)


def _stop(project, error: ProjectRuleError):
    db.session.rollback()
    flash(str(error), "error")

    return redirect(_back(project))


def _points(amount) -> str:
    return f"{format_number(amount)} {'punto' if amount == 1 else 'puntos'}"
