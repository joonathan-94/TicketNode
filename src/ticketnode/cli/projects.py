"""Comandos de los proyectos (solo desarrollo, por ahora)."""

import click
from flask import Flask, current_app

from ..seeds import DemoProjectsError, seed_demo_projects


def register(app: Flask) -> None:
    @app.cli.command("seed-demo-projects")
    def seed_demo_projects_command() -> None:
        """Carga cinco proyectos de ejemplo, de todas las formas de trabajo, seis plantillas y dos portafolios.

        Requiere seed-demo (las personas y los grupos). Si están los tickets y los equipos de
        demostración, vincula cada tarea con los suyos. No duplica los proyectos ya cargados: les
        agrega lo terminado, las horas, los vínculos, las dependencias, la línea base, cómo iban, los
        sprints, las versiones, los errores que escalaron los tickets, los documentos, los registros de
        riesgos y decisiones, las reglas, las tareas que se repiten, las plantillas y los portafolios
        que falten. No se ejecuta con APP_ENV=production.
        """

        if current_app.config["APP_ENV"] == "production":
            raise click.ClickException(
                "Los datos de demostración no se cargan en producción."
            )

        try:
            result = seed_demo_projects()
        except DemoProjectsError as error:
            raise click.ClickException(str(error)) from error

        click.echo(
            f"Proyectos demo creados: {result.created}. Tareas nuevas: {result.tasks}. "
            f"Omitidos (ya existían): {result.skipped}. "
            f"Vínculos con tickets y equipos demo: {result.linked}. "
            f"Dependencias entre tareas: {result.dependencies}. "
            f"Líneas base: {result.baselines}. "
            f"Actualizaciones de estado: {result.updates}. "
            f"Tareas estimadas en horas: {result.estimated}. "
            f"Sprints: {result.sprints}. "
            f"Versiones: {result.releases}. "
            f"Errores escalados: {result.reports}. "
            f"Documentos: {result.documents}. "
            f"Riesgos y decisiones: {result.register}. "
            f"Reglas: {result.rules}. "
            f"Tareas que se repiten: {result.recurring}. "
            f"Plantillas: {result.templates}. "
            f"Portafolios: {result.portfolios}. "
            f"Tareas de tickets: {result.ticket_tasks}."
        )

        for warning in result.warnings:
            click.echo(f"Aviso: {warning}")
