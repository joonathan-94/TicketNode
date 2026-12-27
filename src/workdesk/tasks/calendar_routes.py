"""La página «Calendario» (docs/11, 41.1 quater). Tiene su propio blueprint porque reúne las tareas de
todos los proyectos."""

from datetime import timedelta

from flask import Blueprint, redirect, render_template, request, url_for

from ..cleaning import parse_int
from ..extensions import db
from ..formatting import local_day
from ..projects.access import require_module_on, return_url, staff_only
from ..query_params import FIRST_DATE, LAST_DATE, date_arg
from ..security import current_actor
from ..sla.periods import current_time
from .calendar import LAYER_LABELS, MAX_SHOWN, Period, Span, load_calendar, save_layers

bp = Blueprint("calendar", __name__)
bp.before_request(require_module_on)


@bp.get("/calendar")
@staff_only
def index():
    """`vista` es el mes (por defecto) o la semana, y `fecha`, un día de los que se quieren ver."""
    today = local_day(current_time())
    asked = request.args.get("vista")
    period = Period.SEMANA if asked == Period.SEMANA else Period.MES
    span = Span(period, date_arg("fecha") or today)

    def link(day, period=period) -> str | None:
        """El calendario en ese día. Hoy no necesita fecha: el enlace sirve también mañana."""
        if not FIRST_DATE <= day <= LAST_DATE:
            return None

        return url_for(
            "calendar.index",
            vista=None if period == Period.MES else period.value,
            fecha=None if day == today else day.isoformat(),
        )

    # Al pasar del mes a la semana (o al revés) se sigue viendo hoy, si estaba a la vista.
    near = today if today in span else span.first

    return render_template(
        "tasks/calendar.html",
        calendar=load_calendar(current_actor(), span, today),
        span=span,
        today=today,
        previous_url=link(span.first - timedelta(days=1)),
        next_url=link(span.last + timedelta(days=1)),
        today_url=link(today),
        period_urls=[
            ("Mes", link(near, Period.MES), period == Period.MES),
            ("Semana", link(near, Period.SEMANA), period == Period.SEMANA),
        ],
        week_url=lambda day: link(day, Period.SEMANA),
        layer_labels=LAYER_LABELS,
        max_shown=MAX_SHOWN,
        here=request.full_path.rstrip("?"),
    )


@bp.post("/calendar/layers")
@staff_only
def layers():
    """Guarda qué quiere ver la persona. Los proyectos que estaban en la lista llegan en
    `listado`, y los que siguen marcados, en `proyecto`."""

    def numbers(name: str) -> set[int]:
        return {number for text in request.form.getlist(name) if (number := parse_int(text))}

    save_layers(
        current_actor(),
        request.form.getlist("capa"),
        listed=numbers("listado"),
        shown=numbers("proyecto"),
    )
    db.session.commit()

    return redirect(return_url(None) or url_for("calendar.index"))
