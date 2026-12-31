"""Formularios de la base de conocimiento. Validan la forma de los datos; las reglas las
aplica `knowledge/service.py`."""

from flask_wtf import FlaskForm
from wtforms import StringField, TextAreaField
from wtforms.validators import DataRequired, Length, ValidationError

from ..catalogs.forms import OptionalIntegerField
from ..cleaning import MAX_REASON_LENGTH, normalize_newlines, strip_text
from ..models.article import (
    ARTICLE_TYPE_LABELS,
    MAX_ARTICLE_CONTENT_LENGTH,
    MAX_ARTICLE_TITLE_LENGTH,
    ArticleType,
)
from ..models.article import ArticleVisibility as Visibility

VISIBILITY_CHOICES = (
    (Visibility.PRIVADO.value, "Privado: solo el personal de soporte"),
    (Visibility.PUBLICO.value, "Público: también los solicitantes"),
)


class ArticleForm(FlaskForm):
    """Crear y editar un artículo."""

    titulo = StringField(
        "Título",
        filters=[strip_text],
        validators=[
            DataRequired(message="El título es obligatorio."),
            Length(
                max=MAX_ARTICLE_TITLE_LENGTH,
                message=f"Máximo {MAX_ARTICLE_TITLE_LENGTH} caracteres.",
            ),
        ],
    )
    contenido = TextAreaField(
        "Contenido",
        filters=[normalize_newlines],
        validators=[
            DataRequired(message="El contenido es obligatorio."),
            Length(
                max=MAX_ARTICLE_CONTENT_LENGTH,
                message=f"Máximo {MAX_ARTICLE_CONTENT_LENGTH} caracteres.",
            ),
        ],
    )
    categoria = OptionalIntegerField("Categoría")
    visibilidad = StringField("Visibilidad")
    tipo = StringField("Tipo", default=ArticleType.ARTICULO.value)
    # Solo al editar: queda junto a la versión que se guarda.
    motivo = StringField(
        "Motivo del cambio",
        filters=[strip_text],
        validators=[Length(max=MAX_REASON_LENGTH, message=f"Máximo {MAX_REASON_LENGTH} caracteres.")],
    )
    # Solo al editar: la versión con la que se abrió la pantalla.
    version = OptionalIntegerField("Versión")

    def __init__(self, *args, category_choices, **kwargs):
        super().__init__(*args, **kwargs)
        self.category_choices = list(category_choices)
        self.visibility_choices = list(VISIBILITY_CHOICES)
        self.type_choices = [(code.value, label) for code, label in ARTICLE_TYPE_LABELS.items() if code != ArticleType.AYUDA]

    def validate_categoria(self, field):
        if field.data not in {code for code, _label in self.category_choices}:
            raise ValidationError("Elige una categoría disponible.")

    def validate_visibilidad(self, field):
        if field.data not in {code for code, _label in self.visibility_choices}:
            raise ValidationError("Elige si el artículo es público o privado.")

    def validate_tipo(self, field):
        if field.data not in {code for code, _label in self.type_choices}:
            raise ValidationError("Elige el tipo de artículo.")
