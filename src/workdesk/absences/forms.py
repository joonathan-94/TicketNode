from flask_wtf import FlaskForm
from wtforms import StringField, TextAreaField

from ..catalogs.forms import OptionalIntegerField
from .service import FIELDS, AbsenceDataError


class AbsenceForm(FlaskForm):
    """Los campos son textos sin validadores: las reglas están en `absences/service.py`, que
    devuelve cada problema con el nombre de su campo."""

    usuario_id = OptionalIntegerField("Persona")
    motivo = StringField("Motivo")
    fecha_inicio = StringField("Primer día")
    fecha_fin = StringField("Último día")
    jornada = StringField("Jornada")
    detalle = TextAreaField("Detalle")
    version = OptionalIntegerField("Versión")

    def raw(self) -> dict:
        return {name: self[name].data for name in FIELDS}

    def add_problems(self, error: AbsenceDataError) -> None:
        for name, message in error.problems.items():
            self[name].errors = [message]


class CancelForm(FlaskForm):
    version = OptionalIntegerField("Versión")
