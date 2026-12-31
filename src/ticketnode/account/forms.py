from flask_wtf import FlaskForm
from wtforms import BooleanField, PasswordField, RadioField, SelectChoice
from wtforms.validators import AnyOf, DataRequired, EqualTo, Optional

from ..models import ContrastPreference, TextSize, ThemePreference


class ChangePasswordForm(FlaskForm):
    """Formulario de cambio de contraseña propio.

    Solo valida la forma (campos presentes y confirmación coincidente).
    Las reglas de la contraseña viven en la política de contraseñas
    (security/password_policy.py) para que exista una única fuente.
    """

    current_password = PasswordField(
        "Contraseña actual",
        validators=[DataRequired(message="Ingresa tu contraseña actual.")],
    )

    new_password = PasswordField(
        "Nueva contraseña",
        validators=[DataRequired(message="Ingresa la nueva contraseña.")],
    )

    confirm_password = PasswordField(
        "Confirmar nueva contraseña",
        validators=[
            DataRequired(message="Confirma la nueva contraseña."),
            EqualTo(
                "new_password",
                message="Las contraseñas no coinciden.",
            ),
        ],
    )


# Cada opción con su nombre y una línea que la explica (la usa la tarjeta de «Mi cuenta»).
THEME_OPTIONS = (
    (ThemePreference.SISTEMA.value, "Según el sistema", "Claro u oscuro, como lo tenga tu equipo."),
    (ThemePreference.CLARO.value, "Claro", "Fondos claros sin blanco puro, para no deslumbrar."),
    (ThemePreference.OSCURO.value, "Oscuro", "Fondos oscuros, más descansado con poca luz."),
)
TEXT_SIZE_OPTIONS = (
    (TextSize.NORMAL.value, "Normal", "El tamaño de tu navegador."),
    (TextSize.GRANDE.value, "Grande", "Un poco más, para leer sin acercarte."),
    (TextSize.MUY_GRANDE.value, "Muy grande", "Un cuarto más grande en toda la aplicación."),
)
CONTRAST_OPTIONS = (
    (ContrastPreference.NORMAL.value, "Normal", "Suave, para pasar muchas horas."),
    (ContrastPreference.ALTO.value, "Alto", "Texto más oscuro, bordes marcados y enlaces subrayados."),
)


class ShortcutsForm(FlaskForm):
    atajos_teclado = BooleanField("Usar atajos de teclado en los proyectos")


def _choice(label: str, options) -> RadioField:
    # Sin `validate_choice`: ese control rechaza también la opción que no se envió.
    return RadioField(
        label,
        choices=[SelectChoice(value, text) for value, text, _hint in options],
        validate_choice=False,
        validators=[Optional(), AnyOf([value for value, _text, _hint in options])],
    )


class AppearanceForm(FlaskForm):
    """Cómo ve TicketNode cada persona. La tarjeta de «Mi cuenta» envía las tres elecciones; el
    menú del usuario, solo la del botón que se pulsó. Al menos una tiene que llegar."""

    preferencia_tema = _choice("Tema", THEME_OPTIONS)
    tamano_texto = _choice("Tamaño del texto", TEXT_SIZE_OPTIONS)
    contraste = _choice("Contraste", CONTRAST_OPTIONS)

    def choices_sent(self) -> dict[str, str]:
        fields = (self.preferencia_tema, self.tamano_texto, self.contraste)

        return {field.name: field.data for field in fields if field.data}
