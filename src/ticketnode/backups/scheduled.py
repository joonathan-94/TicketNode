"""El respaldo automático (RN-285): uno al día, desde la hora que elija el Administrador.

Lo ejecuta el planificador. **Toca** cuando la última vez que dio esa hora no hubo después
ni un respaldo (de cualquier origen) ni un intento automático: así, un equipo apagado de
noche respalda al encenderse, y un fallo no se repite en cada pasada.
"""

import contextlib
from datetime import datetime, timedelta
from pathlib import Path

from flask import current_app
from sqlalchemy import func, literal, select, text

from .. import settings
from ..audit import AuditAction, AuditResult
from ..configuration import value_of
from ..extensions import db
from ..formatting import app_zone, local_day
from ..models import AdminAuditLog
from .creation import BackupResult, create_backup
from .package import backup_files, backup_name

_LOCK_PREFIX = "ticketnode-respaldo-automatico:"


def due_moment(now: datetime) -> datetime:
    """La última vez, hasta `now`, que dio la hora del respaldo."""
    hour = value_of(settings.BACKUP_AUTO_HOUR)
    day = local_day(now)
    moment = datetime(day.year, day.month, day.day, hour, tzinfo=app_zone())

    return moment if moment <= now else moment - timedelta(days=1)


def _last_automatic_event() -> AdminAuditLog | None:
    return db.session.scalar(
        select(AdminAuditLog)
        .where(
            AdminAuditLog.accion == AuditAction.RESPALDO_CREADO,
            AdminAuditLog.valor_nuevo["automatico"].as_boolean(),
        )
        .order_by(AdminAuditLog.fecha_hora.desc(), AdminAuditLog.id.desc())
        .limit(1)
    )


def last_failure() -> AdminAuditLog | None:
    """El último intento automático, si falló."""
    event = _last_automatic_event()

    return event if event is not None and event.resultado == AuditResult.FALLIDO else None


def _pending(now: datetime) -> bool:
    due = due_moment(now)
    # El nombre lleva la fecha en UTC: ordena como el tiempo.
    since = backup_name(due)

    if any(path.name >= since for path in backup_files(Path(current_app.config["BACKUPS_DIR"]))):
        return False

    event = _last_automatic_event()

    return event is None or event.fecha_hora < due


@contextlib.contextmanager
def _only_one():
    """Que dos planificadores no respalden a la vez: el segundo no espera, se retira."""
    with db.engine.connect() as connection, connection.begin():
        connection.execute(text("SET LOCAL idle_in_transaction_session_timeout = 0"))
        key = func.hashtext(literal(_LOCK_PREFIX) + func.current_schema())
        yield connection.scalar(select(func.pg_try_advisory_xact_lock(key)))


def run_scheduled_backup(now: datetime) -> BackupResult | None:
    """Respalda si toca. `None` si no tocaba; lanza `BackupError` si falló."""
    if not value_of(settings.BACKUP_AUTO_ENABLED):
        return None

    with _only_one() as free:
        if not free or not _pending(now):
            return None

        return create_backup(now=now, automatic=True)
