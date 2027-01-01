from flask_wtf import FlaskForm
from wtforms import BooleanField, StringField

from ..projects.forms import ChoiceTextField, IdListField


class ShiftForm(FlaskForm):
    """Sin validadores propios: las reglas están en `shifts.py`."""

    nombre = StringField("Nombre")
    dias_semana = IdListField("Días en que empieza")
    hora_inicio = StringField("Desde las")
    hora_fin = StringField("Hasta las")
    cubre_feriados = BooleanField("También en feriados")
    rota_cada = ChoiceTextField("Rota cada cuántas semanas")
    fecha_inicio = StringField("Rotación desde")
    personas = IdListField("Personas")

    def raw(self) -> dict:
        return {name: field.data for name, field in self._fields.items() if name != "csrf_token"}


class ReplacementForm(FlaskForm):
    fecha = StringField("Día")
    titular_id = ChoiceTextField("En lugar de")
    reemplazo_id = ChoiceTextField("Cubre")

    def raw(self) -> dict:
        return {name: field.data for name, field in self._fields.items() if name != "csrf_token"}


class ConfirmForm(FlaskForm):
    pass
