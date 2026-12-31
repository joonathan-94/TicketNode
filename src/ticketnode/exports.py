"""Exportar tablas a CSV y a XLSX (RF-099 a RF-101; docs/12, fase 8).

Lo usan el listado de tickets, los reportes y la auditoría. Cada pantalla decide **qué**
filas y columnas exporta, con sus mismos filtros y permisos; aquí solo se escriben.

Las dos reglas de seguridad viven aquí, una sola vez:

- **Nada se convierte en fórmula al abrir el archivo** (CSV injection, OWASP). En CSV, un
  texto que empieza por `=`, `+`, `-`, `@`, tabulador o retorno de carro se escribe con un
  apóstrofo delante, y la hoja de cálculo lo muestra como texto. En XLSX todo texto se
  escribe con el tipo «texto»: `openpyxl` convertiría por su cuenta en fórmula cualquier
  texto que empiece por `=` (por ejemplo, un título `=HYPERLINK(...)`).
- **Ningún carácter de control llega al archivo:** el XML de un XLSX no los admite y un
  texto escrito por una persona (o un navegador, en la auditoría) podría traerlos.

El CSV va en UTF-8 con BOM (así Excel reconoce las tildes), separado por comas y con fin
de línea `\\r\\n` (RFC 4180). Las fechas se escriben en la hora local de la aplicación.

El XLSX sale listo para trabajar: encabezados con filtro y siempre a la vista, columnas del
ancho de su contenido, lo urgente en color, gráficos propios de Excel, preparado para imprimir
y con una hoja (`About`) que dice quién lo generó, cuándo, con qué filtros y qué significa cada
cifra. Un archivo que circula sin su contexto se malinterpreta.
"""

import csv
import io
import re
import threading
from collections.abc import Callable, Iterable, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime
from enum import StrEnum
from itertools import chain, islice
from math import ceil

from flask import Response, abort, flash, redirect, request, url_for
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.chart import BarChart, LineChart, Reference
from openpyxl.chart.axis import ChartLines
from openpyxl.chart.label import DataLabelList
from openpyxl.chart.shapes import GraphicalProperties
from openpyxl.drawing.line import LineProperties
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from .audit import AuditAction, record_admin_event
from .extensions import db
from .formatting import app_zone, local_day
from .security import current_actor

# Lo más que se exporta de una vez: más filas piden acotar los filtros.
MAX_EXPORT_ROWS = 50_000

# Exportaciones a la vez en este proceso. Una de 50 000 filas en Excel ocupa un hilo del
# servidor y un núcleo durante unos 10 s (medido en el cierre de `v0.8.0`): sin tope, unas
# pocas personas exportando a la vez dejarían sin hilos libres a todas las demás. Con el tope
# ocupado se pide reintentar, sin hacer esperar a nadie.
MAX_CONCURRENT_EXPORTS = 2
_EXPORT_SLOTS = threading.BoundedSemaphore(MAX_CONCURRENT_EXPORTS)
EXPORTS_BUSY_MESSAGE = "Hay otras exportaciones en curso. Inténtalo de nuevo en unos segundos."

# Lo que hace que una hoja de cálculo interprete un texto como fórmula (OWASP).
FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r")

# Los caracteres de control que el XML no admite (los mismos que rechaza `openpyxl`).
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")

DATETIME_FORMAT = "%Y-%m-%d %H:%M"
DATE_FORMAT = "%Y-%m-%d"
XLSX_DATETIME_FORMAT = "dd-mm-yyyy hh:mm"
XLSX_DATE_FORMAT = "dd-mm-yyyy"
MAX_SHEET_TITLE = 31


class ExportFormat(StrEnum):
    CSV = "csv"
    XLSX = "xlsx"


MIMETYPES = {
    ExportFormat.CSV: "text/csv; charset=utf-8",
    ExportFormat.XLSX: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}


def parse_format(value: str | None) -> ExportFormat | None:
    """El formato pedido en la URL, o None si no es uno de los dos."""
    try:
        return ExportFormat(value)
    except ValueError:
        return None


class Mark(StrEnum):
    """Cómo se destaca un valor en el XLSX; el texto ya dice lo mismo."""

    BAD = "bad"
    WARN = "warn"
    GOOD = "good"


@dataclass(frozen=True)
class Graph:
    """Un gráfico de Excel junto a su tabla: la primera columna da los nombres y `columns`,
    los encabezados que se dibujan."""

    title: str
    columns: Sequence[str]
    kind: str = "bar"


@dataclass(frozen=True)
class Table:
    """Una tabla para exportar: `title` nombra su hoja en un XLSX.

    `marks` dice qué valores se destacan en cada columna: `{"SLA": {"Vencido": Mark.BAD}}`."""

    title: str
    headers: Sequence[str]
    rows: Iterable[Sequence]
    graph: Graph | None = None
    marks: Mapping[str, Mapping[str, Mark]] = field(default_factory=dict)


@dataclass(frozen=True)
class About:
    """La hoja que explica un XLSX. En un reporte es la portada (`cover`); en un listado va al
    final, para que el archivo abra en los datos."""

    title: str
    # Con qué se generó: (nombre, valor).
    facts: Sequence[tuple[str, object]]
    # Qué significa cada cifra: (nombre, explicación).
    notes: Sequence[tuple[str, str]] = ()
    # Lo que conviene mirar, en frases.
    findings: Sequence[str] = ()
    cover: bool = False


# --- Valores -------------------------------------------------------------------------


def clean_text(value: str) -> str:
    """El texto sin caracteres de control (los saltos de línea y tabuladores se quedan)."""
    return _CONTROL.sub("", value)


def neutralize(value: str) -> str:
    """Un texto que una hoja de cálculo no ejecutará como fórmula al abrir un CSV."""
    return "'" + value if value.startswith(FORMULA_STARTS) else value


def _local(value: datetime) -> datetime:
    """La fecha en la hora local de la aplicación y sin zona (Excel no guarda zonas)."""
    if value.tzinfo is not None:
        value = value.astimezone(app_zone())

    return value.replace(tzinfo=None)


def csv_value(value) -> str:
    if value is None:
        return ""

    if isinstance(value, bool):
        return "Sí" if value else "No"

    if isinstance(value, datetime):
        return _local(value).strftime(DATETIME_FORMAT)

    if isinstance(value, date):
        return value.strftime(DATE_FORMAT)

    if isinstance(value, int | float):
        return str(value)

    return neutralize(clean_text(str(value)))


# --- Formatos ------------------------------------------------------------------------


def to_csv(table: Table) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow([csv_value(header) for header in table.headers])

    for row in table.rows:
        writer.writerow([csv_value(value) for value in row])

    return ("﻿" + buffer.getvalue()).encode("utf-8")


# El aspecto del XLSX: el azul de la marca en los encabezados y tonos suaves en lo destacado.
_INK = "111827"
_MUTED = "64748B"
_BRAND = "1D4ED8"
_SECOND = "0D9488"
_GRID = "DDE3EA"
_HEADER_FONT = Font(bold=True, color="FFFFFF")
_HEADER_FILL = PatternFill("solid", fgColor="1E3A8A")
_HEADER_ALIGNMENT = Alignment(vertical="center", wrap_text=True)
# Sobre sus cifras, con lugar para el botón del filtro.
_NUMBER_HEADER_ALIGNMENT = Alignment(horizontal="right", vertical="center", wrap_text=True, indent=2)
_LINE = Border(bottom=Side(style="thin", color="DDE3EA"))
_MARKS = {
    Mark.BAD: (Font(color="991B1B", bold=True), PatternFill("solid", fgColor="FEE2E2")),
    Mark.WARN: (Font(color="92400E", bold=True), PatternFill("solid", fgColor="FEF3C7")),
    Mark.GOOD: (Font(color="166534"), PatternFill("solid", fgColor="DCFCE7")),
}

# Las filas que se miran para decidir el ancho de cada columna, y sus límites.
WIDTH_SAMPLE = 200
MIN_WIDTH = 10
MAX_WIDTH = 60


def to_xlsx(tables: Sequence[Table], about: About | None = None) -> bytes:
    """Un libro con una hoja por tabla, en modo de solo escritura (no guarda en memoria
    las celdas ya escritas)."""
    workbook = Workbook(write_only=True)
    workbook.properties.creator = "TicketNode"
    used_titles: set[str] = set()

    if about is not None:
        workbook.properties.title = clean_text(about.title)

    if about is not None and about.cover:
        _write_about(workbook, about, "Portada", used_titles)

    for table in tables:
        _write_table(workbook, table, used_titles)

    if about is not None and not about.cover:
        _write_about(workbook, about, "Acerca de", used_titles)

    buffer = io.BytesIO()
    workbook.save(buffer)

    return buffer.getvalue()


def _write_table(workbook, table: Table, used_titles: set[str]) -> None:
    sheet = workbook.create_sheet(_sheet_title(table.title, used_titles))
    rows = iter(table.rows)
    sample = list(islice(rows, WIDTH_SAMPLE))
    marks = {
        index: table.marks[header]
        for index, header in enumerate(table.headers)
        if header in table.marks
    }

    # En solo escritura, lo de la hoja va antes que la primera fila.
    sheet.freeze_panes = "A2"
    sheet.sheet_view.showGridLines = False
    sheet.sheet_properties.tabColor = _BRAND
    _page(sheet)
    sheet.print_title_rows = "1:1"

    for index, header in enumerate(table.headers):
        longest = max((_length(row[index]) for row in sample), default=0)
        # El encabezado lleva al lado el botón del filtro.
        width = min(MAX_WIDTH, max(MIN_WIDTH, longest + 2, len(header) + 6))
        sheet.column_dimensions[get_column_letter(index + 1)].width = width

    sheet.row_dimensions[1].height = 24
    sheet.append(
        [
            _header_cell(sheet, header, number=any(_is_right_aligned(row[index]) for row in sample))
            for index, header in enumerate(table.headers)
        ]
    )
    count = 0

    for row in chain(sample, rows):
        count += 1
        sheet.append(
            [
                _xlsx_cell(sheet, value, mark=marks[index].get(value) if index in marks else None)
                for index, value in enumerate(row)
            ]
        )

    if count:
        sheet.auto_filter.ref = f"A1:{get_column_letter(len(table.headers))}{count + 1}"

    if table.graph is not None and count > 1:
        _add_graph(sheet, table, sample, count)


def _page(sheet) -> None:
    """Al imprimir: apaisado, a lo ancho de la hoja y con su nombre y número al pie."""
    sheet.page_setup.orientation = "landscape"
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.oddFooter.left.text = "TicketNode · &A"
    sheet.oddFooter.right.text = "Página &P de &N"


def _length(value) -> int:
    if isinstance(value, datetime):
        return len(XLSX_DATETIME_FORMAT)

    if isinstance(value, date):
        return len(XLSX_DATE_FORMAT)

    return 0 if value is None else max(len(line) for line in str(value).split("\n"))


def _is_right_aligned(value) -> bool:
    """Excel pone a la derecha los números y las fechas."""
    return isinstance(value, int | float | date) and not isinstance(value, bool)


def _header_cell(sheet, text: str, number: bool = False):
    cell = _xlsx_cell(sheet, text, font=_HEADER_FONT)
    cell.fill = _HEADER_FILL
    cell.alignment = _NUMBER_HEADER_ALIGNMENT if number else _HEADER_ALIGNMENT

    return cell


def _add_graph(sheet, table: Table, sample: list, count: int) -> None:
    """El gráfico, a la derecha de la tabla: es de Excel, así que se copia y se edita. Una sola
    cifra por elemento son barras acostadas con su valor: los nombres largos se leen enteros."""
    columns = [list(table.headers).index(header) for header in table.graph.columns]
    lying = table.graph.kind != "line" and len(columns) == 1
    chart = LineChart() if table.graph.kind == "line" else BarChart()
    chart.title = table.graph.title
    # Sin esto, Excel los dibuja encima del gráfico.
    chart.title.overlay = False
    chart.width, chart.height = 22, 10.5
    chart.x_axis.delete = False
    chart.y_axis.delete = lying
    chart.y_axis.majorGridlines = (
        None
        if lying
        else ChartLines(spPr=GraphicalProperties(ln=LineProperties(solidFill=_GRID, w=9525)))
    )

    if lying:
        chart.type = "bar"
        chart.gapWidth = 45
        # De arriba abajo, en el orden de la tabla.
        chart.x_axis.scaling.orientation = "maxMin"
        chart.height = max(6, min(16, 3 + count * 0.9))
    elif isinstance(chart, BarChart):
        chart.gapWidth = 60
    else:
        # Con muchas fechas, solo algunas llevan su nombre.
        chart.x_axis.tickLblSkip = max(1, ceil(count / 5))

    largest = max((row[index] or 0 for row in sample for index in columns), default=0)

    if largest <= 5:
        # Nada de «medio ticket» en el eje.
        chart.y_axis.majorUnit = 1

    for color, index in zip((_BRAND, _SECOND, "D97706"), columns, strict=False):
        chart.add_data(
            Reference(sheet, min_col=index + 1, min_row=1, max_row=count + 1), titles_from_data=True
        )
        series = chart.series[-1]

        if isinstance(chart, LineChart):
            series.graphicalProperties.line.solidFill = color
            series.graphicalProperties.line.width = 25400
            series.smooth = False
        else:
            series.graphicalProperties.solidFill = color

    chart.set_categories(Reference(sheet, min_col=1, min_row=2, max_row=count + 1))

    if lying:
        chart.legend = None
        chart.dataLabels = DataLabelList(
            showVal=True, showSerName=False, showCatName=False, showLegendKey=False, showPercent=False
        )
    elif len(columns) == 1:
        chart.legend = None
    else:
        chart.legend.position = "b"
        chart.legend.overlay = False

    sheet.add_chart(chart, f"{get_column_letter(len(table.headers) + 2)}2")


def _write_about(workbook, about: About, title: str, used_titles: set[str]) -> None:
    sheet = workbook.create_sheet(_sheet_title(title, used_titles))
    sheet.sheet_view.showGridLines = False
    sheet.sheet_properties.tabColor = _SECOND
    _page(sheet)
    sheet.column_dimensions["A"].width = 34
    sheet.column_dimensions["B"].width = 96
    wrap = Alignment(horizontal="left", vertical="top", wrap_text=True)

    def line(name, value=None, font=None, height=None):
        cells = [_xlsx_cell(sheet, name, font=font or Font(color=_MUTED)), _xlsx_cell(sheet, value)]

        for cell in cells:
            cell.alignment = wrap

            if value is not None:
                cell.border = _LINE

        if height:
            sheet.row_dimensions[sheet._current_row + 1].height = height

        sheet.append(cells)

    def heading(text):
        sheet.append([])
        line(text, font=Font(bold=True, size=12, color="1E3A8A"), height=20)

    line("TicketNode", font=Font(bold=True, color=_BRAND))
    line(about.title, font=Font(bold=True, size=18, color=_INK), height=28)
    sheet.append([])

    for name, value in about.facts:
        line(name, value)

    if about.findings:
        heading("Lo que conviene mirar")

        for number, text in enumerate(about.findings, start=1):
            line(f"{number}.", text)

    if about.notes:
        heading("Qué significa cada cifra")

        for name, text in about.notes:
            line(name, text)


def _xlsx_cell(sheet, value, font=None, mark: Mark | None = None):
    if isinstance(value, datetime):
        value = _local(value)
    elif isinstance(value, bool):
        value = "Sí" if value else "No"
    elif value is not None and not isinstance(value, int | float | date):
        value = clean_text(str(value))

    cell = WriteOnlyCell(sheet, value=value)

    if isinstance(value, str):
        # Texto, siempre: `openpyxl` haría una fórmula de lo que empieza por `=`.
        cell.data_type = "s"
    elif isinstance(value, datetime):
        cell.number_format = XLSX_DATETIME_FORMAT
    elif isinstance(value, date):
        cell.number_format = XLSX_DATE_FORMAT
    elif isinstance(value, float):
        cell.number_format = "0.00"

    if font is not None:
        cell.font = font

    if mark is not None:
        cell.font, cell.fill = _MARKS[mark]

    return cell


def _sheet_title(title: str, used: set[str]) -> str:
    """Un nombre de hoja válido (sin `[]:*?/\\`, hasta 31 caracteres) y sin repetir."""
    base = re.sub(r"[\[\]:*?/\\]", " ", title).strip()[:MAX_SHEET_TITLE] or "Hoja"
    candidate, number = base, 2

    while candidate.lower() in used:
        suffix = f" ({number})"
        candidate, number = base[: MAX_SHEET_TITLE - len(suffix)] + suffix, number + 1

    used.add(candidate.lower())

    return candidate


# --- Rastro y respuesta -------------------------------------------------------------


@contextmanager
def export_slot():
    """Reserva un lugar para exportar: entrega `True` si lo había y `False` si no, sin esperar."""
    acquired = _EXPORT_SLOTS.acquire(blocking=False)

    try:
        yield acquired
    finally:
        if acquired:
            _EXPORT_SLOTS.release()


def begin_consistent_read() -> None:
    """Hace que el resto de la petición lea una sola foto de la base (`REPEATABLE READ`).

    Una exportación cuenta sus filas y después las lee por tramos. Con el aislamiento por
    defecto (`READ COMMITTED`) cada consulta ve lo confirmado hasta ese momento: un ticket o un
    evento nuevo, que va primero en el orden, desplazaría las filas entre un tramo y el
    siguiente, y una saldría dos veces y otra ninguna (y las filas auditadas no serían las
    exportadas). Termina antes la transacción que la petición ya había abierto (cargar a la
    persona, leer la configuración), que solo había leído.
    """
    db.session.commit()
    db.session.connection(execution_options={"isolation_level": "REPEATABLE READ"})


def record_export(actor, *, what: str, label: str, fmt: ExportFormat, rows: int, filters: dict):
    """Deja en la auditoría quién exportó qué, en qué formato, cuántas filas y con qué
    filtros (RN-180). Sin commit: lo confirma quien llama, antes de enviar el archivo."""
    record_admin_event(
        AuditAction.DATOS_EXPORTADOS,
        actor=actor,
        entity_type="exportacion",
        detail=f"{label} ({fmt.value.upper()}, {rows} {'fila' if rows == 1 else 'filas'})",
        new_value={
            "exportacion": what,
            "formato": fmt.value,
            "filas": rows,
            "filtros": {key: value for key, value in filters.items() if value not in (None, "")},
        },
    )


def too_many_rows_message(rows: int) -> str:
    return (
        f"La exportación tendría {rows:,} filas y el máximo es {MAX_EXPORT_ROWS:,}: "
        "acota los filtros e inténtalo de nuevo."
    ).replace(",", ".")


def export_response(
    fmt: ExportFormat, tables: Sequence[Table], basename: str, about: About | None = None
) -> Response:
    """El archivo para descargar. En CSV va la primera tabla (quien llama prepara una sola);
    en XLSX, todas, una por hoja, y la hoja `about`. `basename` debe ser ASCII y sin extensión."""
    body = to_csv(tables[0]) if fmt is ExportFormat.CSV else to_xlsx(tables, about)
    response = Response(body, mimetype=MIMETYPES[fmt])
    response.headers["Content-Disposition"] = f'attachment; filename="{basename}.{fmt.value}"'
    # Un dato personal no se queda en ninguna caché (las cabeceras comunes ya lo piden).
    response.headers["Cache-Control"] = "no-store"

    return response


def about_export(title: str, now: datetime, facts=(), **extra) -> About:
    """La hoja que explica una exportación: quién la generó, cuándo y lo propio de cada una."""
    actor = current_actor()

    return About(
        title,
        [
            ("Generado por", f"{actor.nombre} {actor.apellido} ({actor.username})"),
            ("Generado el", now),
            *facts,
        ],
        **extra,
    )


@dataclass(frozen=True)
class Export:
    """Lo que se va a descargar. `tables` y `about` se llaman después de comprobar el tope."""

    rows: int
    tables: Callable[[], Sequence[Table]]
    about: Callable[[], About]
    # Lo que queda en la auditoría: los filtros, ya validados.
    params: dict


def download(
    build: Callable[[ExportFormat, datetime], Export],
    *,
    back: str,
    what: str,
    label: str,
    basename: str,
    **path,
):
    """El camino de toda exportación (RN-180): el formato, el lugar para exportar, una sola foto
    de la base, el tope de filas, la auditoría y el archivo. `build` se llama ya con esa foto;
    si algo no se puede, vuelve a la pantalla `back` con sus mismos filtros."""
    # Importado aquí: el paquete `sla` trae sus rutas, que llegan hasta este módulo.
    from .sla.periods import current_time

    fmt = parse_format(request.args.get("formato"))

    if fmt is None:
        abort(404)

    def stop(message: str):
        flash(message, "warning")
        params = {name: value for name, value in request.args.items() if name != "formato"}

        return redirect(url_for(back, **{**params, **path}))

    with export_slot() as free:
        if not free:
            return stop(EXPORTS_BUSY_MESSAGE)

        begin_consistent_read()
        now = current_time()
        export = build(fmt, now)

        if export.rows > MAX_EXPORT_ROWS:
            return stop(too_many_rows_message(export.rows))

        record_export(
            current_actor(), what=what, label=label, fmt=fmt, rows=export.rows, filters=export.params
        )
        response = export_response(
            fmt, export.tables(), f"{basename}-{local_day(now).isoformat()}", export.about()
        )
        # La auditoría se confirma con el archivo ya escrito y antes de enviarlo.
        db.session.commit()

        return response
