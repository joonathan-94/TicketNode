"""Descargar en CSV o XLSX los proyectos y las tareas de uno (docs/06, RN-238)."""

from flask import request
from flask_login import current_user

from ..exports import Export, about_export, download
from ..formatting import local_day
from ..tasks.table import custom_filters
from ..tasks.views import read_filters
from . import bp
from .access import staff_only, visible_project
from .export import (
    PROJECT_NOTES,
    count_projects,
    exported_tasks,
    project_table,
    task_table,
)
from .routes import read_project_filters


@bp.get("/export")
@staff_only
def export_projects():
    """Los de la portada, con sus filtros."""

    def build(_fmt, now):
        today = local_day(now)
        filters = read_project_filters()

        return Export(
            count_projects(current_user, filters, today=today),
            lambda: [project_table(current_user, filters, today=today)],
            lambda: about_export("Listado de proyectos", now, notes=PROJECT_NOTES),
            _params(),
        )

    return download(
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

    def build(_fmt, now):
        project = visible_project(public_id)
        ids, progress = exported_tasks(
            project, read_filters(project, custom_filters(project)), today=local_day(now)
        )

        return Export(
            len(ids),
            lambda: [task_table(project, ids, progress)],
            lambda: about_export(
                f"Tareas de {project.nombre}",
                now,
                [("Proyecto", f"{project.codigo} {project.nombre}"), ("Avance", f"{progress.percent} %")],
            ),
            _params(),
        )

    return download(
        build,
        back="projects.list_page",
        what="tareas",
        label=f"Tareas de P-{public_id}",
        basename=f"ticketnode-P-{public_id}-tareas",
        public_id=public_id,
    )


def _params() -> dict:
    return {name: value for name, value in request.args.items() if name != "formato"}
