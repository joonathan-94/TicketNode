from flask_wtf import FlaskForm
from wtforms import StringField, TextAreaField
from wtforms.validators import DataRequired, Length

from ..cleaning import strip_text

MAX_TITLE_LENGTH = 100
# Menos que un comentario (5000): queda espacio para lo que la persona añada.
MAX_TEXT_LENGTH = 2000


class ReplyForm(FlaskForm):
    titulo = StringField(
        "Título",
        filters=[strip_text],
        validators=[
            DataRequired(message="Ingresa el título."),
            Length(max=MAX_TITLE_LENGTH, message=f"Máximo {MAX_TITLE_LENGTH} caracteres."),
        ],
    )

    texto = TextAreaField(
        "Texto",
        filters=[strip_text],
        validators=[
            DataRequired(message="Escribe el texto de la respuesta."),
            Length(max=MAX_TEXT_LENGTH, message=f"Máximo {MAX_TEXT_LENGTH} caracteres."),
        ],
    )
