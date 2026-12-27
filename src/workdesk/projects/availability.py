"""Quién falta durante un sprint (docs/06, RN-228).

Informa al decidir cuánto comprometer. No cambia la capacidad, que se escribe en puntos y la decide
el equipo, y nombra a las personas por orden alfabético: no es una comparación entre ellas.
"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from ..absences.queries import periods_between
from ..models import AwayPeriod, Proyecto, User
from ..tasks.workdays import Workdays


@dataclass(frozen=True)
class AwayMember:
    person: User
    periods: list[AwayPeriod]
    days: Decimal

    @property
    def text(self) -> str:
        return "; ".join(period.text for period in self.periods)


@dataclass(frozen=True)
class TeamAvailability:
    """Los días laborales que suma el equipo entre dos fechas y los que se pierden."""

    team_days: int
    away: list[AwayMember]

    @property
    def days_off(self) -> Decimal:
        return sum((member.days for member in self.away), Decimal(0))


def team_availability(
    project: Proyecto, first: date | None, last: date | None, workdays: Workdays
) -> TeamAvailability | None:
    """`None` si no hay fechas o nadie falta: entonces no hay nada que decir."""
    if first is None or last is None or last < first:
        return None

    people = [m.usuario for m in project.miembros_vigentes if m.usuario.activo]
    periods = periods_between([person.id for person in people], first, last)
    away = []

    for person in sorted(people, key=lambda p: (p.apellido.lower(), p.nombre.lower())):
        # Una ausencia que solo toca el fin de semana no le quita nada al sprint.
        counted = [
            (period, days)
            for period in periods.get(person.id, [])
            if (days := period.days_off(workdays, first, last))
        ]

        if counted:
            away.append(
                AwayMember(person, [p for p, _ in counted], sum(d for _, d in counted))
            )

    if not away:
        return None

    return TeamAvailability(workdays.length(first, last) * len(people), away)
