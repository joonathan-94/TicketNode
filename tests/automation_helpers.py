"""Ayudantes que comparten los módulos de tests de las reglas y de las tareas que se repiten."""

from src.ticketnode.extensions import db
from src.ticketnode.models import (
    Automatizacion,
    EjecucionAutomatizacion,
    TareaRecurrente,
)
from src.ticketnode.projects.rules import add_rule, switch_rule
from src.ticketnode.tasks.recurring import add_recurring
from tests.project_helpers import who


def new_rule(team, project, name="Avisar", *, by="tec", on=True, **raw) -> Automatizacion:
    """Una regla encendida; sin otra acción, avisa a los Responsables del proyecto."""
    data = {"nombre": name, "evento": "CATEGORIA:HECHA", **raw}

    if not any(key.startswith("accion_") for key in data):
        data["accion_aviso"] = "GESTION"

    rule = add_rule(project, data, actor=who(team, by))

    if on:
        switch_rule(rule, True, actor=who(team, by))

    db.session.commit()

    return rule


def runs(rule=None) -> list[EjecucionAutomatizacion]:
    statement = db.select(EjecucionAutomatizacion).order_by(EjecucionAutomatizacion.id)

    if rule is not None:
        statement = statement.where(EjecucionAutomatizacion.automatizacion_id == rule.id)

    return list(db.session.scalars(statement))


def weekly(**changes) -> dict:
    return {
        "titulo": "Revisar los respaldos",
        "frecuencia": "SEMANAL",
        "cada": "1",
        "dias_semana": [1],
        "fecha_inicio": "2026-11-02",
        "plazo": "0",
        **changes,
    }


def new_recurring(team, project, *, by="tec", to=(), labels=(), **changes) -> TareaRecurrente:
    item = add_recurring(
        project,
        weekly(**changes),
        actor=who(team, by),
        assignee_ids=[team[key]["id"] for key in to],
        label_ids=labels,
    )
    db.session.commit()

    return item
