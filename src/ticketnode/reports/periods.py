"""El período de un reporte, leído de la URL: lo comparten los tres reportes."""

from datetime import date

from flask import request

from ..query_params import date_arg
from .queries import (
    DEFAULT_PERIOD_DAYS,
    PERIOD_PRESETS,
    Period,
    preset_period,
    resolve_period,
)

CUSTOM_PERIOD = "personalizado"
PERIOD_LABELS = {
    "7": "7 días",
    "30": "30 días",
    "90": "90 días",
    "365": "Un año",
    CUSTOM_PERIOD: "Personalizado",
}


def read_period(today: date) -> tuple[str, Period]:
    """El período elegido y su clave para el formulario. «Personalizado» usa las fechas
    (corregidas si no tienen sentido); cualquier otro valor, uno de los predefinidos."""
    choice = request.args.get("periodo", "")

    if choice == CUSTOM_PERIOD:
        return CUSTOM_PERIOD, resolve_period(date_arg("desde"), date_arg("hasta"), today)

    days = int(choice) if choice in {str(days) for days in PERIOD_PRESETS} else DEFAULT_PERIOD_DAYS

    return str(days), preset_period(days, today)


def period_params(key: str, period: Period) -> dict:
    """Los parámetros de la URL que reproducen ese período."""
    custom = key == CUSTOM_PERIOD

    return {
        "periodo": key,
        "desde": period.first.isoformat() if custom else None,
        "hasta": period.last.isoformat() if custom else None,
    }


def period_name(period: Period) -> str:
    return f"Del {period.first:%d-%m-%Y} al {period.last:%d-%m-%Y}"
