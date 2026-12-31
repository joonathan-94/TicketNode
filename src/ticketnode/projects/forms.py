from flask_wtf import FlaskForm
from wtforms import BooleanField, HiddenField, StringField, TextAreaField
from wtforms.validators import Length, Optional

from ..catalogs.forms import OptionalIntegerField
from ..cleaning import MAX_REASON_LENGTH, parse_int, strip_text
from .base import ProjectDataError
from .documents import FIELDS as DOCUMENT_FIELDS
from .raid import FIELDS as RAID_FIELDS
from .releases import FIELDS as RELEASE_FIELDS
from .rules import FIELDS as RULE_FIELDS
from .sprints import FIELDS as SPRINT_FIELDS
from .validation import FIELDS


class RuledForm(FlaskForm):
    """Un formulario sin validadores propios: las reglas están en el servicio, que devuelve
    cada problema con el nombre de su campo."""

    def add_problems(self, error: ProjectDataError) -> None:
        for name, message in error.problems.items():
            self[name].errors = [message]


class IdListField(StringField):
    """Varias casillas con el mismo nombre: los ids marcados."""

    def _value(self):
        return ""

    def process_data(self, value):
        self.data = list(value or [])

    def process_formdata(self, valuelist):
        self.data = [number for number in map(parse_int, valuelist) if number]


class ProjectForm(RuledForm):
    nombre = StringField("Nombre")
    objetivo = TextAreaField("Objetivo")
    tipo_id = StringField("Tipo")
    metodologia = StringField("Forma de trabajo")
    prioridad_id = StringField("Prioridad")
    visibilidad = StringField("Quién lo ve")
    grupo_id = StringField("Grupo")
    fecha_inicio = StringField("Inicio previsto")
    fecha_fin = StringField("Término previsto")
    # Solo al crear: después, las personas se administran en «Configuración».
    miembros = IdListField("Personas")

    version = OptionalIntegerField("Versión")

    def raw(self) -> dict:
        return {name: self[name].data for name in FIELDS}


class StateForm(RuledForm):
    nombre = StringField("Nombre")
    categoria = StringField("Categoría")
    tono = StringField("Tono")
    limite_en_curso = OptionalIntegerField("Límite de tareas en curso")

    def raw(self) -> dict:
        return {name: self[name].data for name in ("nombre", "categoria", "tono", "limite_en_curso")}


class LabelForm(RuledForm):
    nombre = StringField("Nombre")
    tono = StringField("Tono")

    def raw(self) -> dict:
        return {"nombre": self.nombre.data, "tono": self.tono.data}


class CustomFieldForm(RuledForm):
    """Un campo personalizado. Las opciones que ya tiene llegan aparte, una por casilla de texto
    (`opcion-<id>`)."""

    nombre = StringField("Nombre")
    tipo = StringField("Tipo")
    nuevas = TextAreaField("Opciones")


class SavedViewForm(RuledForm):
    nombre = StringField("Nombre")
    compartida = BooleanField("Compartirla con el proyecto")


class BaselineForm(RuledForm):
    nota = StringField("Nota")


class SprintForm(RuledForm):
    nombre = StringField("Nombre")
    objetivo = TextAreaField("Objetivo")
    fecha_inicio = StringField("Inicio")
    fecha_fin = StringField("Término")
    capacidad = StringField("Capacidad")
    version = OptionalIntegerField("Versión")

    def raw(self) -> dict:
        return {name: self[name].data for name in SPRINT_FIELDS}


class ReleaseForm(RuledForm):
    nombre = StringField("Nombre")
    descripcion = StringField("De qué se trata")
    fecha_prevista = StringField("Fecha prevista")
    version = OptionalIntegerField("Versión")

    def raw(self) -> dict:
        return {name: self[name].data for name in RELEASE_FIELDS}


class NotesForm(RuledForm):
    notas = TextAreaField("Notas")
    version = OptionalIntegerField("Versión")


class StatusForm(RuledForm):
    salud = StringField("Cómo va")
    texto = TextAreaField("Qué está pasando")


class DocumentForm(RuledForm):
    tipo = StringField("Qué es")
    titulo = StringField("Título")
    contenido = TextAreaField("Contenido")
    version = OptionalIntegerField("Versión")

    def raw(self) -> dict:
        return {name: self[name].data for name in DOCUMENT_FIELDS}


class ChoiceTextField(StringField):
    """Un número que se elige en una lista: sus opciones son textos, como lo que envía el
    navegador, y lo guardado tiene que ser comparable con ellas."""

    def process_data(self, value) -> None:
        super().process_data(None if value is None else str(value))


class RaidForm(RuledForm):
    titulo = StringField("De qué se trata")
    detalle = TextAreaField("Detalle")
    probabilidad = ChoiceTextField("Qué tan probable es")
    impacto = ChoiceTextField("Cuánto afectaría")
    respuesta = TextAreaField("Respuesta")
    responsable_id = ChoiceTextField("Quién está a cargo")
    fecha_revision = StringField("Volver a revisarlo el")
    # Solo al registrar una decisión.
    tomada = BooleanField("Ya está tomada")
    version = OptionalIntegerField("Versión")

    def raw(self) -> dict:
        return {name: self[name].data for name in (*RAID_FIELDS, "tomada")}


class RaidCloseForm(RuledForm):
    estado = StringField("En qué quedó")
    resultado = TextAreaField("Qué pasó")
    version = OptionalIntegerField("Versión")


class RuleForm(RuledForm):
    """Una regla. Cada lista empieza vacía: lo que no se elige no cuenta."""

    nombre = StringField("Nombre")
    evento = StringField("Cuándo actúa")
    condicion_tipo = StringField("Solo si el tipo es")
    condicion_prioridad = StringField("Solo si la prioridad es")
    condicion_etiqueta = StringField("Solo si tiene la etiqueta")
    condicion_campo = StringField("Solo si el campo tiene")
    accion_estado = StringField("Pasarla a")
    accion_responsable = StringField("Asignarla también a")
    accion_etiqueta = StringField("Ponerle la etiqueta")
    accion_sprint = StringField("Pasarla a un sprint")
    accion_aviso = StringField("Avisar")
    version = OptionalIntegerField("Versión")

    def raw(self) -> dict:
        return {name: self[name].data for name in RULE_FIELDS}


class RecurringForm(RuledForm):
    """Una tarea que se repite."""

    titulo = StringField("Título")
    descripcion = TextAreaField("Descripción")
    tipo_id = ChoiceTextField("Tipo")
    prioridad_id = ChoiceTextField("Prioridad")
    responsables = IdListField("Responsables")
    etiquetas = IdListField("Etiquetas")
    frecuencia = StringField("Se repite")
    cada = ChoiceTextField("Cada cuántas semanas o meses")
    dias_semana = IdListField("Qué días")
    dia_mes = ChoiceTextField("Qué día del mes")
    fecha_inicio = StringField("Desde")
    fecha_fin = StringField("Hasta")
    plazo = ChoiceTextField("Días laborales para hacerla")
    version = OptionalIntegerField("Versión")

    def raw(self) -> dict:
        return {
            name: field.data
            for name, field in self._fields.items()
            if name not in ("csrf_token", "version", "responsables", "etiquetas")
        }


class JoinForm(FlaskForm):
    tarea = StringField("Tarea")


class TemplateForm(RuledForm):
    nombre = StringField("Nombre")
    descripcion = TextAreaField("Descripción")
    # La plantilla de ese nombre que la persona aceptó reemplazar.
    reemplazar = OptionalIntegerField("Reemplazar")
    version = OptionalIntegerField("Versión")

    def raw(self) -> dict:
        return {"nombre": self.nombre.data, "descripcion": self.descripcion.data}


class PortfolioForm(RuledForm):
    nombre = StringField("Nombre")
    descripcion = TextAreaField("Qué se busca")
    proyectos = IdListField("Proyectos")
    version = OptionalIntegerField("Versión")

    def raw(self) -> dict:
        return {"nombre": self.nombre.data, "descripcion": self.descripcion.data}


class MemberForm(FlaskForm):
    usuario = OptionalIntegerField("Persona")
    papel = StringField("Papel")


class ActionForm(FlaskForm):
    """Confirmación de una acción. Si el motivo es obligatorio lo decide el servicio; `destino`
    es a quién o a dónde pasan las tareas, cuando la acción lo pide."""

    motivo = StringField(
        "Motivo",
        filters=[strip_text],
        validators=[
            Optional(),
            Length(max=MAX_REASON_LENGTH, message=f"Máximo {MAX_REASON_LENGTH} caracteres."),
        ],
    )
    destino = OptionalIntegerField("Destino")


class RowForm(FlaskForm):
    """Un botón sin más datos que el token CSRF y, a veces, hacia dónde."""

    valor = HiddenField()
