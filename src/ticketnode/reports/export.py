"""La exportación de los reportes (RF-099 a RF-101).

Exporta el mismo reporte que muestra la pantalla, así que trae los mismos filtros y permisos: un
Técnico exporta su fila de la tabla por técnico y nada más (RN-179).

- **XLSX:** una portada con el período, los filtros, lo que conviene mirar y qué significa cada
  cifra, y una hoja por sección, varias con su gráfico.
- **CSV:** un archivo es una sola tabla, así que va en formato «largo»: una fila por cifra,
  con su sección, su elemento, su medida, su valor y, si la tiene, la del período anterior.
  Es la forma que mejor se filtra o se convierte en tabla dinámica. Sale de las mismas hojas.

Los tiempos van en horas con dos decimales (un número con el que se puede calcular), no
como texto, y los porcentajes, como un número con su unidad en el encabezado.
"""

from collections.abc import Sequence

from ..exports import Graph, Table
from .assets import AssetReport
from .charts import WEEKDAY_NAMES, block_name
from .projects import ProjectReport
from .queries import Compliance, Report
from .trends import HOUR_BLOCK, Trends

HOURS = 3600
SUMMARY_HEADERS = ("Medida", "Período", "Período anterior")

TICKET_NOTES = (
    ("Creados", "Los que se crearon en el período."),
    ("Resueltos", "Los que tienen su resolución en el período. Uno reabierto deja de contar hasta que se resuelva de nuevo."),
    ("Sin resolver", "Los que seguían en trabajo al terminar cada tramo: ni resueltos ni cerrados."),
    ("Horas", "Tiempo corrido desde la creación, con noches y fines de semana. La mediana es el caso del medio: no la arrastra uno excepcional."),
    ("Primera respuesta", "El primer comentario público del personal en un ticket creado en el período."),
    ("Cumplimiento del SLA (%)", "De los resueltos en el período que tenían SLA, los que se resolvieron dentro de plazo, en horario laboral."),
    ("Fuera de SLA", "De los creados en el período, los que incumplieron su SLA."),
    ("Por técnico", "Los tickets que cada persona tiene asignados ahora. Uno con dos técnicos cuenta en los dos. No es una comparación entre personas."),
)
SLA_NOTES = {"Cumplimiento del SLA (%)", "Fuera de SLA"}

ASSET_NOTES = (
    ("En servicio", "Los que no se han dado de baja."),
    ("Sin asignar", "Operativos que no tiene nadie: se pueden entregar."),
    ("Revisar reemplazo", "Cumplieron su vida útil o fallaron seguido en los últimos 12 meses."),
    ("Tickets", "Los creados en el período con ese equipo unido, sin los duplicados."),
    ("Tickets por equipo", "Los del modelo repartidos entre sus unidades en servicio: permite comparar modelos con distinta cantidad."),
)

PROJECT_NOTES = (
    ("Tareas", "Las de los proyectos que puedes ver, sin los personales. No cuentan las que tienen subtareas."),
    ("A tiempo (%)", "De las terminadas que tenían fecha de término, las que no la pasaron."),
    ("Según sus fechas", "La salud que TicketNode calcula hoy de cada proyecto en curso."),
)


def hours(seconds: float | None) -> float | None:
    return None if seconds is None else round(seconds / HOURS, 2)


def long_table(tables: Sequence[Table]) -> Table:
    """El CSV: las mismas hojas, una cifra por fila. La primera columna de cada hoja es el
    elemento, salvo en el resumen, donde es la medida."""
    rows = []

    for table in tables:
        for row in table.rows:
            if table.headers == SUMMARY_HEADERS:
                rows.append([table.title, None, *row])
                continue

            element, *values = row
            rows += [
                [table.title, element, measure, value, None]
                for measure, value in zip(table.headers[1:], values, strict=True)
            ]

    return Table("Reporte", ["Sección", "Elemento", "Medida", "Valor", "Período anterior"], rows)


# --- Tickets -----------------------------------------------------------------------------


def _person(user) -> str:
    return "Sin asignar" if user is None else f"{user.nombre} {user.apellido} ({user.username})"


def _span(row) -> str:
    return f"{row.first:%d-%m-%Y}" if row.first == row.last else f"{row.first:%d-%m-%Y} a {row.last:%d-%m-%Y}"


def _percent(compliance: Compliance | None) -> int | None:
    return compliance.percent if compliance else None


def _summary(report: Report, trends: Trends) -> list[list]:
    """Las cifras principales con las del período anterior."""
    current, before = report.resolution.current, report.resolution.previous
    response, response_before = trends.response, trends.response_before
    rows = [
        ["Tickets creados", report.created.current.value, report.created.previous.value],
        ["Tickets resueltos", report.resolved.current.value, report.resolved.previous.value],
        ["Sin resolver al terminar", trends.flow.pending, trends.flow.pending_before],
        ["Tiempo medio de resolución (horas)", hours(current.mean_seconds), hours(before.mean_seconds)],
        ["Mediana del tiempo de resolución (horas)", hours(current.median_seconds), hours(before.median_seconds)],
        ["Mediana de la primera respuesta (horas)", hours(response.median_seconds), hours(response_before.median_seconds)],
    ]

    if report.sla_enabled:
        rows += [
            ["Cumplimiento del SLA (%)", _percent(report.compliance), _percent(report.compliance_before)],
            ["Primera respuesta a tiempo (%)", response.percent, response_before.percent],
            ["Fuera de SLA", report.breached.current.value, report.breached.previous.value],
        ]

    return rows


def _technician_rows(report: Report) -> list[list]:
    rows = [*report.technicians, *([report.unassigned] if report.unassigned else [])]

    def line(row):
        values = [
            _person(row.user),
            row.handled.value,
            row.in_work.value,
            row.resolution.resolved.value,
            hours(row.resolution.mean_seconds),
            hours(row.resolution.median_seconds),
            round(row.minutes / 60, 2),
        ]

        return values + ([row.breached.value, _percent(row.compliance)] if report.sla_enabled else [])

    return [line(row) for row in rows]


def _breakdown(title: str, header: str, rows) -> Table:
    total = sum(row.count.value for row in rows)

    return Table(
        title,
        [header, "Tickets creados", "Del total (%)", "Período anterior"],
        [
            [row.label, row.count.value, round(row.count.value * 100 / total, 1) if total else 0, row.previous]
            for row in rows
        ],
        Graph(title, ["Tickets creados"]),
    )


def ticket_tables(report: Report, trends: Trends) -> list[Table]:
    technicians = ["Técnico", "Gestionados", "En trabajo", "Resueltos", "Tiempo medio (horas)", "Mediana (horas)", "Tiempo anotado (horas)"]
    weeks = ["Semana", "Resueltos", "Tiempo medio (horas)", "Mediana (horas)"]

    if report.sla_enabled:
        technicians += ["Fuera de SLA", "Cumplimiento del SLA (%)"]
        weeks += ["Dentro de plazo", "Fuera de plazo", "Cumplimiento del SLA (%)"]

    def week_row(week):
        values = [
            _span(week),
            week.resolution.resolved.value,
            hours(week.resolution.mean_seconds),
            hours(week.resolution.median_seconds),
        ]
        sla = week.compliance

        return values + ([sla.met.value, sla.missed.value, sla.percent] if sla else [])

    tables = [
        Table("Resumen", SUMMARY_HEADERS, _summary(report, trends)),
        Table(
            "Flujo",
            ["Día" if trends.flow.daily else "Semana", "Creados", "Resueltos", "Sin resolver"],
            [[_span(row), row.created.value, row.resolved.value, row.pending] for row in trends.flow.rows],
            Graph("Lo que entra y lo que se resuelve", ["Creados", "Resueltos"], "line"),
        ),
        Table(
            "Por semana",
            weeks,
            [week_row(week) for week in report.weeks],
            Graph("Horas hasta la resolución", ["Tiempo medio (horas)", "Mediana (horas)"], "line"),
        ),
    ]

    if report.sla_enabled:
        tables.append(
            Table(
                "Cumplimiento del SLA",
                ["Prioridad o grupo", "Dentro de plazo", "Fuera de plazo", "Cumplimiento del SLA (%)"],
                [
                    [f"{kind}: {row.label}", row.compliance.met.value, row.compliance.missed.value, row.compliance.percent]
                    for kind, rows in (
                        ("Prioridad", report.compliance_by_priority),
                        ("Grupo", report.compliance_by_group),
                    )
                    for row in rows
                ],
            )
        )

    return [
        *tables,
        Table(
            "Antigüedad",
            ["Sin resolver desde hace", "Tickets hoy"],
            [[row.label, row.count.value] for row in trends.ages],
            Graph("Antigüedad de lo que sigue sin resolver", ["Tickets hoy"]),
        ),
        _breakdown("Por estado", "Estado", report.by_state),
        _breakdown("Por categoría", "Categoría", report.by_category),
        _breakdown("Por prioridad", "Prioridad", report.by_priority),
        _breakdown("Por tipo", "Tipo", report.by_kind),
        _breakdown("Por grupo", "Grupo", report.by_group),
        _breakdown("Por ubicación", "Ubicación", report.by_location),
        Table(
            "Horas de llegada",
            ["Día", *(block_name(block) for block in range(24 // HOUR_BLOCK))],
            [[name, *row] for name, row in zip(WEEKDAY_NAMES, trends.arrivals.grid, strict=True)],
        ),
        Table("Por técnico", technicians, _technician_rows(report)),
    ]


def ticket_notes(report: Report) -> list[tuple[str, str]]:
    return [note for note in TICKET_NOTES if report.sla_enabled or note[0] not in SLA_NOTES]


# --- Activos -----------------------------------------------------------------------------


def asset_tables(report: AssetReport) -> list[Table]:
    def breakdown(title, header, rows):
        return Table(
            title,
            [header, "Activos"],
            [[row.label, row.count.value] for row in rows],
            Graph(title, ["Activos"]),
        )

    return [
        Table(
            "Resumen",
            SUMMARY_HEADERS,
            [
                ["En servicio", report.in_service.value, None],
                ["Asignados", report.assigned.value, None],
                ["Sin asignar", report.available.value, None],
                ["En reparación", report.in_repair.value, None],
                ["Revisar reemplazo", report.review.value, None],
                ["Con la vida útil cumplida", report.life_over, None],
                ["Garantía por vencer", report.warranty_due.value, None],
                ["Tickets del período", report.tickets, report.tickets_before],
            ],
        ),
        Table(
            "Lo que vence",
            ["Meses", "Desde", "Hasta", "Garantías", "Vidas útiles"],
            [[f"{q.label} {q.last.year}", q.first, q.last, q.warranties, q.lives] for q in report.quarters],
            Graph("Lo que vence en los próximos doce meses", ["Garantías", "Vidas útiles"]),
        ),
        Table(
            "Equipos que más fallan",
            ["Código", "Equipo", "Ubicación", "Tickets"],
            [
                [
                    row.asset.codigo,
                    row.asset.descripcion_corta,
                    row.asset.ubicacion.nombre if row.asset.ubicacion else None,
                    row.tickets,
                ]
                for row in report.failing
            ],
        ),
        Table(
            "Modelos que más fallan",
            ["Modelo", "Tipo", "Equipos en servicio", "Tickets", "Tickets por equipo"],
            [
                [f"{row.brand} {row.model}", row.kind, row.units, row.tickets, round(row.per_unit, 2)]
                for row in report.models
            ],
            Graph("Tickets por equipo", ["Tickets por equipo"]),
        ),
        breakdown("Por tipo", "Tipo", report.by_type),
        breakdown("Por condición", "Condición", report.by_condition),
        breakdown("Por ubicación", "Ubicación", report.by_location),
        breakdown("Por antigüedad", "Antigüedad", report.by_age),
    ]


# --- Proyectos ---------------------------------------------------------------------------


def project_tables(report: ProjectReport, health_marks: dict) -> list[Table]:
    counts, now, before = report.overview.counts, report.tasks, report.tasks_before

    return [
        Table(
            "Resumen",
            SUMMARY_HEADERS,
            [
                ["Proyectos abiertos", counts["todos"], None],
                ["Atrasados", counts["atrasados"], None],
                ["En riesgo", counts["en-riesgo"], None],
                ["En plazo", counts["en-plazo"], None],
                ["Tareas creadas", now.created, before.created],
                ["Tareas terminadas", now.finished, before.finished],
                ["Terminadas a tiempo (%)", now.percent, before.percent],
                ["Tareas vencidas hoy", report.overview.overdue, None],
                ["Tareas sin responsable hoy", report.overview.unassigned, None],
            ],
        ),
        Table(
            "Ritmo",
            ["Fechas", "Creadas", "Terminadas"],
            [[_span(row), row.created, row.finished] for row in report.spans],
            Graph("Tareas creadas y terminadas", ["Creadas", "Terminadas"], "line"),
        ),
        Table(
            "Proyectos",
            ["Proyecto", "Nombre", "Grupo", "Estado", "Según sus fechas", "Avance (%)", "Terminadas en el período", "Vencidas", "Sin responsable", "Término previsto"],
            [
                [
                    row.project.codigo,
                    row.project.nombre,
                    row.project.grupo.nombre if row.project.grupo else None,
                    row.project.estado_nombre,
                    row.health.level.label if row.health.level else None,
                    row.percent,
                    report.finished_by_project.get(row.project.id, 0),
                    row.health.overdue,
                    row.unassigned,
                    row.project.fecha_fin,
                ]
                for row in report.overview.rows
            ],
            marks={"Según sus fechas": health_marks},
        ),
    ]
