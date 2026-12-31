"""Descargar en CSV o XLSX los proyectos y las tareas de uno (docs/06, RN-238)."""

from flask import abort, flash, redirect, request, url_for
from flask_login import current_user

from ..exports import (
    EXPORTS_BUSY_MESSAGE,
    MAX_EXPORT_ROWS,
    begin_consistent_read,
    export_response,
    export_slot,
    parse_format,
    record_export,
    too_many_rows_message,
)
from ..extensions import db
from ..formatting import local_day
from ..security import current_actor
from ..sla.periods import current_time
from ..tasks.table import custom_filters
from ..tasks.views import read_filters
from . import bp
from .access import staff_only, visible_project
from .export import count_projects, exported_tasks, project_table, task_table
from .routes import read_project_filters


@bp.get("/export")
@staff_only
def export_projects():
    """Los de la portada, con sus filtros."""

    def build(today):
        filters = read_project_filters()

        return (
            count_projects(current_user, filters, today=today),
            lambda: project_table(current_user, filters, today=today),
        )

    return _export(
        build,
        back="projects.index",
        what="proyectos",
        label="Listado de proyectos",
        basename="ticketnode-proyectos",
    )


@bp.get("/<int:public_id>/export")
@staff_only
def export_tasks(public_id: int):
    """Las tareas de un proyecto, con los filtros de la vista desde la que se pide."""
    visible_project(public_id)

    def build(today):
        project = visible_project(public_id)
        ids, progress = exported_tasks(
            project, read_filters(project, custom_filters(project)), today=today
        )

        return len(ids), lambda: task_table(project, ids, progress)

    return _export(
        build,
        back="projects.list_page",
        what="tareas",
        label=f"Tareas de P-{public_id}",
        basename=f"ticketnode-P-{public_id}-tareas",
        public_id=public_id,
    )


def _export(build, *, back: str, what: str, label: str, basename: str, **path):
    """`build` da cuántas filas son y cómo se arma la tabla; se llama ya con la foto de la base."""
    fmt = parse_format(request.args.get("formato"))

    if fmt is None:
        abort(404)

    params = {name: value for name, value in request.args.items() if name != "formato"}

    def stop(message: str):
        flash(message, "warning")

        return redirect(url_for(back, **{**params, **path}))

    with export_slot() as free:
        if not free:
            return stop(EXPORTS_BUSY_MESSAGE)

        begin_consistent_read()
        today = local_day(current_time())
        rows, table = build(today)

        if rows > MAX_EXPORT_ROWS:
            return stop(too_many_rows_message(rows))

        record_export(current_actor(), what=what, label=label, fmt=fmt, rows=rows, filters=params)
        response = export_response(fmt, [table()], f"{basename}-{today.isoformat()}")
        # La auditoría se confirma con el archivo ya escrito y antes de enviarlo.
        db.session.commit()

        return response
