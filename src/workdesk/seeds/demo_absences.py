"""Las ausencias de demostración (solo desarrollo).

Usa el servicio real, así valida y audita como la aplicación. Las fechas se calculan desde el día de
la carga, en días laborales. No toca a quien ya tiene alguna ausencia registrada: volver a
ejecutarlo no duplica ni cambia nada.
"""

from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import delete

from ..absences.service import AbsenceRuleError, create_absence
from ..extensions import db
from ..formatting import local_day
from ..models import (
    AbsenceReason,
    Ausencia,
    DayPart,
    Notificacion,
    NotificationEvent,
    User,
)
from ..security import can_manage_absences_of
from ..sla.periods import current_time
from ..tasks.workdays import Workdays


@dataclass(frozen=True)
class DemoAbsence:
    who: str
    reason: AbsenceReason
    # Días laborales desde el de la carga, y cuántos dura.
    start: int
    length: int = 1
    part: DayPart = DayPart.COMPLETA
    detail: str = ""
    # Quién la registra, si no es la propia persona.
    by: str | None = None


DEMO_ABSENCES = (
    DemoAbsence("francisca.munoz", AbsenceReason.VACACIONES, -30, 5),
    DemoAbsence(
        "felipe.araya",
        AbsenceReason.LICENCIA,
        0,
        3,
        detail="Avisó por teléfono a primera hora.",
        by="matias.fuentes",
    ),
    DemoAbsence(
        "diego.soto",
        AbsenceReason.PERMISO,
        2,
        part=DayPart.MANANA,
        detail="Trámite en el Registro Civil.",
    ),
    DemoAbsence("valentina.pizarro", AbsenceReason.VACACIONES, 6, 10),
    DemoAbsence(
        "marcela.rojas", AbsenceReason.OTRO, 15, 2, detail="Jornada de planificación anual."
    ),
)


class DemoAbsencesError(RuntimeError):
    """No se pudo cargar la demostración; el mensaje dice por qué."""


@dataclass
class DemoAbsencesResult:
    created: int = 0
    skipped: int = 0


def absence_dates(item: DemoAbsence, today: date, workdays: Workdays) -> tuple[date, date]:
    first = workdays.starting(workdays.moved(workdays.starting(today), item.start))

    return first, workdays.ending(workdays.moved(first, item.length))


def seed_demo_absences(now: datetime | None = None) -> DemoAbsencesResult:
    """Crea las ausencias que falten, en una sola transacción. `now` lo fijan las pruebas."""
    result = DemoAbsencesResult()
    today = local_day(now or current_time())
    workdays = Workdays()

    try:
        users = _users()
        taken = set(db.session.scalars(db.select(Ausencia.usuario_id)))

        for item in DEMO_ABSENCES:
            person = users[item.who]

            if person.id in taken:
                result.skipped += 1
                continue

            first, last = absence_dates(item, today, workdays)
            other = users.get(item.by)
            # Si alguien cambió los grupos de la demostración, la registra ella misma.
            by_other = other is not None and can_manage_absences_of(other, person)
            create_absence(
                person.id,
                {
                    "motivo": item.reason.value,
                    "fecha_inicio": first.isoformat(),
                    "fecha_fin": last.isoformat(),
                    "jornada": item.part.value,
                    "detalle": item.detail,
                },
                actor=other if by_other else person,
            )
            result.created += 1

        # La campana de la demostración la llena `seed-demo-notifications`.
        db.session.execute(
            delete(Notificacion).where(
                Notificacion.tipo_evento == NotificationEvent.AUSENCIA.value,
                Notificacion.fecha_creacion == db.func.now(),
            )
        )
        db.session.commit()
    except AbsenceRuleError as error:
        db.session.rollback()
        raise DemoAbsencesError(f"No se cargó ninguna ausencia. {error}") from error
    except Exception:
        db.session.rollback()
        raise

    return result


def _users() -> dict[str, User]:
    wanted = {item.who for item in DEMO_ABSENCES} | {item.by for item in DEMO_ABSENCES if item.by}
    found = {
        user.username: user
        for user in db.session.scalars(db.select(User).where(User.username.in_(wanted)))
        if user.activo
    }

    if missing := sorted(wanted - set(found)):
        raise DemoAbsencesError(
            f"Faltan usuarios de demostración activos ({', '.join(missing)}): "
            "ejecuta antes seed-demo."
        )

    return found
