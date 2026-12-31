"""El respaldo automático del planificador (docs/06, RN-285)."""

from datetime import UTC, datetime, timedelta

import pytest

from src.ticketnode import scheduler, settings
from src.ticketnode.backups import BackupError, creation, scheduled
from src.ticketnode.backups.package import backup_files, backup_name
from src.ticketnode.configuration import forget_cached_settings
from src.ticketnode.extensions import db
from src.ticketnode.models import AdminAuditLog, Notificacion, NotificationEvent
from src.ticketnode.system.status import system_status
from tests.backup_helpers import needs_tools

HOUR = 2


@pytest.fixture()
def folder(app, tmp_path, monkeypatch):
    target = tmp_path / "respaldos"
    target.mkdir()
    monkeypatch.setitem(app.config, "BACKUPS_DIR", str(target))
    return target


@pytest.fixture()
def enabled(app, monkeypatch):
    monkeypatch.setitem(app.config, settings.BACKUP_AUTO_ENABLED.key, True)
    monkeypatch.setitem(app.config, settings.BACKUP_AUTO_HOUR.key, HOUR)


@pytest.fixture()
def broken(monkeypatch):
    def fail(moment):
        raise BackupError("No se encontró pg_dump.")

    monkeypatch.setattr(creation, "_create", fail)


def run(app, now=None):
    with app.app_context():
        forget_cached_settings()
        return scheduler.run_backup(now or datetime.now(UTC))


def attempts(app):
    with app.app_context():
        return db.session.query(AdminAuditLog).filter_by(accion="RESPALDO_CREADO").count()


def test_it_is_off_until_the_administrator_turns_it_on(app, folder):
    assert run(app) == (0, 0)
    assert attempts(app) == 0


def test_the_due_moment_is_the_last_time_the_hour_came_up(app, enabled):
    with app.app_context():
        # Santiago está en UTC-3 en diciembre: las 02:00 son las 05:00 UTC.
        after = datetime(2026, 12, 10, 6, 0, tzinfo=UTC)
        before = datetime(2026, 12, 10, 4, 0, tzinfo=UTC)

        assert scheduled.due_moment(after) == datetime(2026, 12, 10, 5, 0, tzinfo=UTC)
        assert scheduled.due_moment(before) == datetime(2026, 12, 9, 5, 0, tzinfo=UTC)


@needs_tools
def test_it_creates_one_backup_a_day(app, folder, enabled):
    assert run(app) == (1, 0)
    assert run(app) == (0, 0)
    assert len(list(backup_files(folder))) == 1

    with app.app_context():
        event = db.session.query(AdminAuditLog).filter_by(accion="RESPALDO_CREADO").one()
        assert event.valor_nuevo["automatico"] is True


def test_a_backup_made_after_the_hour_is_enough(app, folder, enabled):
    (folder / backup_name(datetime.now(UTC))).write_bytes(b"")

    assert run(app) == (0, 0)
    assert attempts(app) == 0


def test_a_failure_is_not_repeated_and_reaches_the_administrators(app, folder, enabled, broken, make_user):
    admin = make_user("ADMINISTRADOR")
    make_user("TECNICO")

    assert run(app) == (0, 1)
    assert run(app) == (0, 0)
    assert attempts(app) == 1

    with app.app_context():
        notice = db.session.query(Notificacion).one()
        assert notice.usuario_id == admin["id"]
        assert notice.tipo_evento == NotificationEvent.RESPALDO_FALLIDO
        assert "pg_dump" in notice.mensaje


def test_the_next_day_it_tries_again(app, folder, enabled, broken):
    run(app)

    assert run(app, datetime.now(UTC) + timedelta(days=1)) == (0, 1)


def test_the_system_status_says_that_it_failed(app, folder, enabled, broken):
    run(app)

    with app.app_context():
        component = next(item for item in system_status() if item.name == "Respaldos")

    assert "automático falló" in component.summary
    assert ("Automático", "Cada día desde las 02:00") in component.details


def test_the_notice_opens_the_backups_screen(app, client, folder, enabled, broken, make_user):
    admin = make_user("ADMINISTRADOR")
    run(app)

    with app.app_context():
        notice_id = db.session.query(Notificacion.id).scalar()

    client.post("/login", data={"username": admin["username"], "password": admin["password"]})
    response = client.post(f"/notifications/{notice_id}/open")

    assert response.location.endswith("/admin/backups")
    page = client.get("/admin/backups").get_data(as_text=True)
    assert "cada día desde las 02:00" in page
    assert "(automático)" in page


def test_the_backup_runs_inside_a_whole_pass(app, folder, enabled, broken):
    with app.app_context():
        result = scheduler.run_once()

    assert (result.backups, result.failures) == (0, 1)
