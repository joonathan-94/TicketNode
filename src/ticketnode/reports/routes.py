"""Los reportes: tickets (`/reports`), activos (`/reports/assets`) y proyectos
(`/reports/projects`), con su exportación (UI-012, RF-098 a RF-101).

Solo el personal: el Solicitante recibe 403 (RN-179), y el de proyectos es de Supervisión, como su
panel. La autorización está dos veces: en la ruta (`roles_required`) y en la función que arma cada
reporte. Todo se lee de la URL y lo que no corresponde a ninguna opción se ignora, como en el resto
de filtros. Las pantallas solo leen; las exportaciones traen las mismas cifras y dejan constancia en
la auditoría (RN-180).
"""

from dataclasses import dataclass

from flask import abort, render_template, request

from .. import settings
from ..assets.queries import list_locations
from ..catalogs.service import list_categories, list_priorities
from ..configuration import value_of
from ..dashboard.requester import local_today
from ..exports import Export, ExportFormat, about_export, download
from ..models.activo import ASSET_TYPE_LABELS
from ..models.ticket import KIND_CHOICES, TicketKind
from ..projects.access import leads_only
from ..projects.export import HEALTH_MARKS
from ..projects.queries import list_groups
from ..query_params import choice_arg, value_arg
from ..security import (
    STAFF_ROLES,
    can_view_every_technician_report,
    can_view_reports,
    current_actor,
    roles_required,
)
from ..tickets.queries import list_group_options, list_technician_options
from . import bp
from .assets import AssetReport, AssetReportFilters, build_asset_report
from .charts import (
    arrival_rows,
    bars,
    columns_chart,
    compliance_chart,
    compliance_tone,
    count_delta,
    flow_chart,
    pending_chart,
    percent_delta,
    resolution_chart,
    sparkline,
    tasks_chart,
    time_delta,
)
from .export import (
    ASSET_NOTES,
    PROJECT_NOTES,
    asset_tables,
    long_table,
    project_tables,
    ticket_notes,
    ticket_tables,
)
from .insights import find_insights
from .periods import (
    CUSTOM_PERIOD,
    PERIOD_LABELS,
    period_name,
    period_params,
    read_period,
)
from .projects import ProjectReport, ProjectReportFilters, build_project_report
from .queries import Comparison, Count, Report, ReportFilters, build_report
from .trends import Trends, build_trends

staff_only = roles_required(*STAFF_ROLES)

# Las barras que se ven de un desglose largo; el resto se despliega.
VISIBLE_BARS = 6


@dataclass(frozen=True)
class _ReportRequest:
    """Lo que la URL pide al reporte, ya validado: lo comparten la pantalla y la
    exportación, así que el archivo trae las cifras que se ven."""

    report: Report
    trends: Trends
    period_key: str
    options: dict

    @property
    def params(self) -> dict:
        """Los parámetros de la URL que reproducen este reporte."""
        filters = self.report.filters

        return {
            **period_params(self.period_key, filters.period),
            "grupo": filters.group_id,
            "tecnico": filters.technician_id,
            "categoria": filters.category_id,
            "prioridad": filters.priority_id,
            "tipo": filters.kind,
        }

    def active_filters(self) -> list[tuple[str, dict]]:
        """Cada filtro aplicado, con los parámetros de la pantalla sin él (para quitarlo)."""
        keys = {"Grupo": "grupo", "Técnico": "tecnico", "Categoría": "categoria", "Prioridad": "prioridad",
                "Tipo": "tipo"}

        return [
            (f"{label}: {name}", {**self.params, keys[label]: None})
            for label, name in self.filter_names().items()
        ]

    def filter_names(self) -> dict:
        """Los filtros aplicados, con sus nombres."""
        filters = self.report.filters
        chosen = {
            "Grupo": (self.options["groups"], filters.group_id),
            "Técnico": (self.options["technicians"], filters.technician_id),
            "Categoría": (self.options["categories"], filters.category_id),
            "Prioridad": (self.options["priorities"], filters.priority_id),
        }
        names = {}

        for label, (items, chosen_id) in chosen.items():
            for item in items:
                if item.id == chosen_id:
                    names[label] = (
                        f"{item.nombre} {item.apellido}" if label == "Técnico" else item.nombre
                    )

        if filters.kind:
            names["Tipo"] = TicketKind(filters.kind).label

        return names


def _read_report() -> _ReportRequest:
    actor = current_actor()

    if not can_view_reports(actor):
        abort(403)

    every = can_view_every_technician_report(actor)
    options = {
        "groups": list_group_options(),
        # Un Técnico solo puede filtrar por sí mismo: la pantalla no compara personas.
        "technicians": list_technician_options() if every else [actor],
        "categories": list_categories(""),
        "priorities": list_priorities(""),
    }
    period_key, period = read_period(local_today())

    report = build_report(
        actor,
        ReportFilters(
            period,
            group_id=choice_arg("grupo", options["groups"]),
            technician_id=choice_arg("tecnico", options["technicians"]),
            category_id=choice_arg("categoria", options["categories"]),
            priority_id=choice_arg("prioridad", options["priorities"]),
            kind=value_arg("tipo", dict(KIND_CHOICES)),
        ),
    )

    # Los filtros ya corregidos por el reporte: un Técnico no puede filtrar por otra persona.
    return _ReportRequest(report, build_trends(actor, report.filters, report.now), period_key, options)


def _common(period_key: str, period, tab: str, params: dict) -> dict:
    """Lo que necesitan las tres pantallas: las pestañas, el período y los enlaces."""
    tabs = [
        ("tickets", "Tickets", "ticket-detailed", "reports.reports_page"),
        ("activos", "Activos", "pc-display", "reports.assets_page"),
    ]

    if can_view_every_technician_report(current_actor()) and value_of(settings.PROJECTS_ENABLED):
        tabs.append(("proyectos", "Proyectos", "kanban", "reports.projects_page"))

    return {
        "tabs": tabs,
        "tab": tab,
        "period": period,
        "period_key": period_key,
        "period_labels": PERIOD_LABELS,
        "custom_period": CUSTOM_PERIOD,
        # El período se conserva al cambiar de pestaña; los filtros propios de cada una, no.
        "period_params": period_params(period_key, period),
        "params": params,
    }


def _facts(period, names: dict) -> list[tuple[str, str]]:
    return [
        ("Período", period_name(period)),
        ("Comparado con", period_name(period.previous())),
        *names.items(),
    ]


def _name_of(items, item_id: int | None) -> str | None:
    return next((item.nombre for item in items if item.id == item_id), None)


def _export(fmt, tables: list, about, params: dict) -> Export:
    """En CSV, todas las hojas en una sola tabla."""
    tables = [long_table(tables)] if fmt is ExportFormat.CSV else tables

    return Export(sum(len(table.rows) for table in tables), lambda: tables, about, params)


# --- Tickets --------------------------------------------------------------------------------


@bp.get("")
@staff_only
def reports_page():
    request_data = _read_report()
    report, trends = request_data.report, request_data.trends
    flow, resolution = trends.flow, report.resolution

    return render_template(
        "reports/index.html",
        **_common(request_data.period_key, report.filters.period, "tickets", request_data.params),
        report=report,
        trends=trends,
        **request_data.options,
        active_filters=request_data.active_filters(),
        # Con un período que llega hasta hoy, lo que queda sin resolver es un listado.
        pending_params=(
            trends.pending.params if report.filters.period.last == local_today() else None
        ),
        findings=find_insights(report, trends),
        visible_bars=VISIBLE_BARS,
        state_bars=bars(report.by_state),
        category_bars=bars(report.by_category),
        priority_bars=bars(report.by_priority),
        kind_bars=bars(report.by_kind),
        kinds=KIND_CHOICES,
        group_bars=bars(report.by_group),
        location_bars=bars(report.by_location),
        age_bars=bars(trends.ages),
        arrivals=arrival_rows(trends.arrivals),
        charts={
            "flow": flow_chart(flow),
            "pending": pending_chart(flow),
            "compliance": compliance_chart(report.weeks) if report.sla_enabled else None,
            "resolution": resolution_chart(report.weeks),
        },
        sparks={
            "created": sparkline([row.created.value for row in flow.rows]),
            "resolved": sparkline([row.resolved.value for row in flow.rows]),
            "pending": sparkline([row.pending for row in flow.rows]),
            "resolution": sparkline([week.resolution.median_seconds for week in report.weeks]),
            "compliance": sparkline(
                [week.compliance.percent if week.compliance else None for week in report.weeks]
            ),
        },
        deltas={
            "created": count_delta(report.created),
            "resolved": count_delta(report.resolved, "up"),
            "pending": count_delta(
                Comparison(Count(flow.pending, None), Count(flow.pending_before, None)), "down"
            ),
            "resolution": time_delta(
                resolution.current.median_seconds,
                resolution.previous.median_seconds,
                resolution.previous.resolved.value,
            ),
            "response": time_delta(
                trends.response.median_seconds,
                trends.response_before.median_seconds,
                trends.response_before.answered,
            ),
            "compliance": (
                percent_delta(
                    report.compliance.percent,
                    report.compliance_before.percent,
                    report.compliance_before.total,
                )
                if report.sla_enabled
                else None
            ),
        },
        compliance_tone=compliance_tone,
    )


@bp.get("/export")
@staff_only
def export_report():
    """El reporte que se ve, en CSV o XLSX (RF-099 a RF-101). Queda en la auditoría."""

    def build(fmt, now):
        data = _read_report()
        report = data.report

        return _export(
            fmt,
            ticket_tables(report, data.trends),
            lambda: about_export(
                "Reporte de tickets",
                now,
                _facts(report.filters.period, data.filter_names()),
                notes=ticket_notes(report),
                findings=[finding.text for finding in find_insights(report, data.trends)],
                cover=True,
            ),
            data.params,
        )

    return download(
        build,
        back="reports.reports_page",
        what="reportes",
        label="Reporte de tickets",
        basename="ticketnode-reporte-tickets",
    )


# --- Activos --------------------------------------------------------------------------------


def _read_assets() -> tuple[AssetReport, str, list, dict]:
    locations = list_locations()
    period_key, period = read_period(local_today())
    kind = request.args.get("tipo", "")
    report = build_asset_report(
        current_actor(),
        AssetReportFilters(
            period,
            kind=kind if kind in ASSET_TYPE_LABELS else "",
            location_id=choice_arg("ubicacion", locations),
        ),
    )
    params = {
        **period_params(period_key, period),
        "tipo": report.filters.kind or None,
        "ubicacion": report.filters.location_id,
    }

    return report, period_key, locations, params


@bp.get("/assets")
@staff_only
def assets_page():
    report, period_key, locations, params = _read_assets()
    quarters = report.quarters

    return render_template(
        "reports/assets.html",
        **_common(period_key, report.filters.period, "activos", params),
        report=report,
        types=ASSET_TYPE_LABELS,
        location_options=[(location.id, location.nombre) for location in locations],
        visible_bars=VISIBLE_BARS,
        type_bars=bars(report.by_type),
        condition_bars=bars(report.by_condition),
        location_bars=bars(report.by_location),
        age_bars=bars(report.by_age),
        tickets_delta=count_delta(
            Comparison(Count(report.tickets, None), Count(report.tickets_before, None)), "down"
        ),
        active_filters=[
            (f"{label}: {name}", {**params, key: None})
            for label, key, name in (
                ("Tipo", "tipo", ASSET_TYPE_LABELS.get(report.filters.kind)),
                ("Ubicación", "ubicacion", _name_of(locations, report.filters.location_id)),
            )
            if name
        ],
        vence_chart=columns_chart(
            [f"De {quarter.first:%d-%m-%Y} a {quarter.last:%d-%m-%Y}" for quarter in quarters],
            [quarter.label for quarter in quarters],
            ("Vidas útiles", [quarter.lives for quarter in quarters]),
            ("Garantías", [quarter.warranties for quarter in quarters]),
        ),
    )


@bp.get("/assets/export")
@staff_only
def export_assets():
    def build(fmt, now):
        report, _key, locations, params = _read_assets()
        names = {
            "Tipo": ASSET_TYPE_LABELS.get(report.filters.kind),
            "Ubicación": _name_of(locations, report.filters.location_id),
        }

        return _export(
            fmt,
            asset_tables(report),
            lambda: about_export(
                "Reporte de activos",
                now,
                _facts(report.filters.period, {k: v for k, v in names.items() if v}),
                notes=ASSET_NOTES,
                cover=True,
            ),
            params,
        )

    return download(
        build,
        back="reports.assets_page",
        what="reportes",
        label="Reporte de activos",
        basename="ticketnode-reporte-activos",
    )


# --- Proyectos ------------------------------------------------------------------------------


def _read_projects() -> tuple[ProjectReport, str, list, dict]:
    if not value_of(settings.PROJECTS_ENABLED):
        abort(404)

    groups = list_groups()
    period_key, period = read_period(local_today())
    report = build_project_report(
        current_actor(), ProjectReportFilters(period, choice_arg("grupo", groups))
    )

    return (
        report,
        period_key,
        groups,
        {**period_params(period_key, period), "grupo": report.filters.group_id},
    )


@bp.get("/projects")
@leads_only
def projects_page():
    report, period_key, groups, params = _read_projects()
    name = _name_of(groups, report.filters.group_id)

    return render_template(
        "reports/projects.html",
        **_common(period_key, report.filters.period, "proyectos", params),
        report=report,
        groups=[(group.id, group.nombre) for group in groups],
        active_filters=[(f"Grupo: {name}", {**params, "grupo": None})] if name else [],
        chart_data=tasks_chart(report.spans),
        deltas={
            "finished": count_delta(
                Comparison(Count(report.tasks.finished, None), Count(report.tasks_before.finished, None)),
                "up",
            ),
            "on_time": percent_delta(
                report.tasks.percent,
                report.tasks_before.percent,
                report.tasks_before.on_time + report.tasks_before.late,
            ),
        },
        spark=sparkline([span.finished for span in report.spans]),
    )


@bp.get("/projects/export")
@leads_only
def export_projects():
    def build(fmt, now):
        report, _key, groups, params = _read_projects()
        group = _name_of(groups, report.filters.group_id)

        return _export(
            fmt,
            project_tables(report, HEALTH_MARKS),
            lambda: about_export(
                "Reporte de proyectos",
                now,
                _facts(report.filters.period, {"Grupo": group} if group else {}),
                notes=PROJECT_NOTES,
                cover=True,
            ),
            params,
        )

    return download(
        build,
        back="reports.projects_page",
        what="reportes",
        label="Reporte de proyectos",
        basename="ticketnode-reporte-proyectos",
    )
