"""Comandos de las ausencias (solo desarrollo, por ahora)."""

import click
from flask import Flask, current_app

from ..seeds import DemoAbsencesError, seed_demo_absences


def register(app: Flask) -> None:
    @app.cli.command("seed-demo-absences")
    def seed_demo_absences_command() -> None:
        """Carga ausencias de ejemplo: una en curso, tres próximas y una que ya pasó.

        Requiere seed-demo (las personas). No toca a quien ya tiene alguna ausencia
        registrada y no se ejecuta con APP_ENV=production.
        """

        if current_app.config["APP_ENV"] == "production":
            raise click.ClickException(
                "Los datos de demostración no se cargan en producción."
            )

        try:
            result = seed_demo_absences()
        except DemoAbsencesError as error:
            raise click.ClickException(str(error)) from error

        click.echo(
            f"Ausencias demo creadas: {result.created}. "
            f"Omitidas (la persona ya tenía alguna): {result.skipped}."
        )
