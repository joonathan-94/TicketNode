from flask_wtf import FlaskForm
from wtforms import StringField, TextAreaField

from ..projects.forms import ChoiceTextField, IdListField


class RecurringTicketForm(FlaskForm):
    """Sin validadores propios: las reglas están en el servicio."""

    titulo = StringField("Título")
    descripcion = TextAreaField("Descripción")
    categoria_id = ChoiceTextField("Categoría")
    prioridad_id = ChoiceTextField("Prioridad")
    ubicacion_id = ChoiceTextField("Ubicación")
    grupo_id = ChoiceTextField("Grupo")
    frecuencia = StringField("Se repite")
    cada = ChoiceTextField("Cada cuántas semanas o meses")
    dias_semana = IdListField("Qué días")
    dia_mes = ChoiceTextField("Qué día del mes")
    fecha_inicio = StringField("Desde")
    fecha_fin = StringField("Hasta")

    def raw(self) -> dict:
        return {name: field.data for name, field in self._fields.items() if name != "csrf_token"}


class ConfirmForm(FlaskForm):
    pass
