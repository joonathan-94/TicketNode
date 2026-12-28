"""Cuándo toca una tarea que se repite (docs/06, RN-256).

Aquí solo hay fechas del calendario: el lunes, el día 15. Que una caiga en feriado lo resuelve quien
la crea, que la pasa al siguiente día laboral (`recurring.py`).
"""

import calendar
from datetime import date, timedelta

from ..models import Frequency

WEEKDAYS = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")
LAST_DAY = 31

_ONE_DAY = timedelta(days=1)


def next_date(item, after: date) -> date | None:
    """La primera fecha posterior a `after`, o None si ya no queda ninguna. Las semanas y los meses se
    cuentan desde el de `fecha_inicio`."""
    day = max(after + _ONE_DAY, item.fecha_inicio)

    if item.frecuencia == Frequency.SEMANAL:
        day = _next_weekday(item, day)
    elif item.frecuencia == Frequency.MENSUAL:
        day = _next_monthday(item, day)

    return None if item.fecha_fin is not None and day > item.fecha_fin else day


def _next_weekday(item, day: date) -> date:
    first_week = _monday(item.fecha_inicio)

    # Como mucho hay que cruzar un ciclo entero de semanas.
    while (
        day.isoweekday() not in item.dias_semana
        or (_monday(day) - first_week).days // 7 % item.cada != 0
    ):
        day += _ONE_DAY

    return day


def _next_monthday(item, day: date) -> date:
    first = item.fecha_inicio.year * 12 + item.fecha_inicio.month - 1
    month = day.year * 12 + day.month - 1
    month += -(month - first) % item.cada

    while (found := _day_of(month, item.dia_mes)) < day:
        month += item.cada

    return found


def _day_of(month: int, day: int) -> date:
    """Ese día del mes o, si el mes es más corto, el último."""
    year, index = divmod(month, 12)

    return date(year, index + 1, min(day, calendar.monthrange(year, index + 1)[1]))


def _monday(day: date) -> date:
    return day - timedelta(days=day.weekday())


def cadence_text(item) -> str:
    """«Cada lunes y jueves», «Cada 3 meses, el día 15»."""
    if item.frecuencia == Frequency.DIARIA:
        return "Cada día laboral"

    if item.frecuencia == Frequency.SEMANAL:
        names = [WEEKDAYS[number - 1] for number in sorted(item.dias_semana)]

        if item.cada == 1:
            return f"Cada {_joined(names)}"

        return f"Cada {item.cada} semanas, {_joined([f'el {name}' for name in names])}"

    day = "el último día" if item.dia_mes == LAST_DAY else f"el día {item.dia_mes}"

    return f"Cada mes, {day}" if item.cada == 1 else f"Cada {item.cada} meses, {day}"


def _joined(names: list[str]) -> str:
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} y {names[-1]}"
