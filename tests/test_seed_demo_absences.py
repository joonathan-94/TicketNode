"""Las ausencias de demostración (`seed-demo-absences`)."""

from datetime import date, timedelta

import pytest

from src.ticketnode.extensions import db
from src.ticketnode.formatting import local_day
from src.ticketnode.models import Ausencia, Notificacion, User
from src.ticketnode.seeds import (
    DemoAbsencesError,
    seed_demo_absences,
    seed_demo_groups,
    seed_demo_users,
    seed_roles,
)
from src.ticketnode.seeds.demo_absences import DEMO_ABSENCES, absence_dates
from src.ticketnode.tasks.workdays import Workdays
from tests.demo_data import DEMO_PASSWORD


@pytest.fixture()
def loaded(app, seeded_roles):
    with app.app_context():
        seed_demo_users(DEMO_PASSWORD)
        seed_demo_groups()

        yield seed_demo_absences()


def test_it_shows_every_situation_and_is_idempotent(loaded):
    absences = list(db.session.scalars(db.select(Ausencia)))
    today = Workdays().starting(local_day(db.session.scalar(db.select(db.func.now()))))

    assert (loaded.created, loaded.skipped) == (len(DEMO_ABSENCES), 0)
    assert any(a.periodo.includes(today) for a in absences)
    assert any(a.fecha_inicio > today for a in absences) and any(a.fecha_fin < today for a in absences)
    assert any(a.periodo.half for a in absences)
    assert any(a.usuario_creacion_id != a.usuario_id for a in absences)
    assert db.session.scalar(db.select(db.func.count(Notificacion.id))) == 0

    again = seed_demo_absences()
    assert (again.created, again.skipped) == (0, len(DEMO_ABSENCES))


def test_the_dates_are_working_days_whatever_day_it_is_loaded(app):
    with app.app_context():
        workdays = Workdays()

        for offset in range(400):
            today = date(2026, 12, 25) + timedelta(days=offset)

            for item in DEMO_ABSENCES:
                first, last = absence_dates(item, today, workdays)

                assert workdays.length(first, last) == item.length, (item.who, today)
                assert workdays.works(first) and workdays.works(last)


def test_it_needs_the_demo_users(app, seeded_roles):
    with app.app_context(), pytest.raises(DemoAbsencesError, match="ejecuta antes seed-demo"):
        seed_demo_absences()


def test_who_already_has_an_absence_is_left_alone(loaded):
    diego = db.session.scalar(db.select(User.id).where(User.username == "diego.soto"))
    db.session.execute(db.delete(Ausencia).where(Ausencia.usuario_id != diego))
    db.session.commit()

    assert seed_demo_absences().skipped == 1


def test_without_the_demo_groups_each_person_registers_their_own(app, seeded_roles):
    with app.app_context():
        seed_demo_users(DEMO_PASSWORD)

        assert seed_demo_absences().created == len(DEMO_ABSENCES)
        assert all(a.usuario_creacion_id == a.usuario_id for a in db.session.scalars(db.select(Ausencia)))


def test_the_command_reports_and_refuses_production(app):
    with app.app_context():
        seed_roles()
        seed_demo_users(DEMO_PASSWORD)

    result = app.test_cli_runner().invoke(args=["seed-demo-absences"])
    assert result.exit_code == 0
    assert f"Ausencias demo creadas: {len(DEMO_ABSENCES)}." in result.output

    app.config["APP_ENV"] = "production"
    result = app.test_cli_runner().invoke(args=["seed-demo-absences"])
    assert result.exit_code != 0 and "producción" in result.output
