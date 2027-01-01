from flask_wtf import FlaskForm
from wtforms import BooleanField, StringField

from ..projects.forms import ChoiceTextField


class TicketRuleForm(FlaskForm):
    """Sin validadores propios: las reglas están en el servicio."""

    nombre = StringField("Nombre")
    estado_id = ChoiceTextField("Estado")
    horas = ChoiceTextField("Horas laborales")
    avisar_solicitantes = BooleanField("Avisar a los solicitantes")
    avisar_tecnicos = BooleanField("Avisar a los técnicos")
    orden = ChoiceTextField("Orden")
    categoria_id = ChoiceTextField("Categoría")
    prioridad_id = ChoiceTextField("Prioridad")
    ubicacion_id = ChoiceTextField("Ubicación")
    grupo_id = ChoiceTextField("Asignar al grupo")
    tecnico_id = ChoiceTextField("Asignar al técnico")
    avisar_supervisores = BooleanField("Avisar a los supervisores")

    def raw(self) -> dict:
        return {name: field.data for name, field in self._fields.items() if name != "csrf_token"}


class ConfirmForm(FlaskForm):
    pass
