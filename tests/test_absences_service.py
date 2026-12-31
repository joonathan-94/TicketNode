"""Las ausencias del personal, sin pantallas (docs/06, RN-225 a RN-229)."""

import json
from datetime import date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError

from src.ticketnode.absences.queries import (
    MINE,
    NOTICE_DAYS,
    PAST,
    TEAM,
    AbsenceFilters,
    away_people,
    list_absences,
    list_managed_people,
    managed_people_condition,
    periods_between,
    visible_absences_condition,
)
from src.ticketnode.absences.service import (
    AbsenceDataError,
    AbsenceRuleError,
    cancel_absence,
    create_absence,
    update_absence,
)
from src.ticketnode.audit import AuditAction
from src.ticketnode.extensions import db
from src.ticketnode.models import (
    Ausencia,
    AwayPeriod,
    DayPart,
    GrupoSupervisor,
    Notificacion,
    User,
    UsuarioGrupo,
)
from src.ticketnode.security import can_manage_absences_of, can_view_absence
from tests import group_helpers
from tests.group_helpers import new_group, user, with_member, with_supervisor
from tests.ticket_helpers import audit_entries, run_in_threads

people = group_helpers.people

SECRET = "Operación de rodilla"
ZONE = "America/Santiago"


@pytest.fixture()
def team(app, people):
    """Marcela (`sup`) supervisa el grupo de Diego (`tec`). Valentina (`tec2`) no tiene grupo."""
    app.config["APP_TIMEZONE"] = ZONE

    with app.app_context():
        group = new_group(people)
        with_supervisor(people, group)
        with_member(people, group)

        yield {**people, "group": group}


def day(offset=0) -> date:
    """Hoy en la zona de las pruebas, también fuera de la aplicación."""
    return datetime.now(ZoneInfo(ZONE)).date() + timedelta(days=offset)


def raw(first=5, last=None, **changes) -> dict:
    return {
        "motivo": "VACACIONES",
        "fecha_inicio": str(day(first)),
        "fecha_fin": "" if last is None else str(day(last)),
        "jornada": "COMPLETA",
        "detalle": "",
        **changes,
    }


def absent(team, key="tec", first=5, last=None, by=None, **changes) -> Ausencia:
    absence = create_absence(
        team[key]["id"], raw(first, last, **changes), actor=user(team, by or key)
    )
    db.session.commit()

    return absence


def problems(call) -> dict[str, str]:
    with pytest.raises(AbsenceDataError) as error:
        call()

    db.session.rollback()

    return error.value.problems


def notices() -> list[tuple[str, str]]:
    rows = db.session.execute(
        db.select(User.username, Notificacion.mensaje)
        .join(User, User.id == Notificacion.usuario_id)
        .order_by(Notificacion.id)
    )

    return [tuple(row) for row in rows]


# --- Registrar -------------------------------------------------------------------------------


def test_a_person_registers_their_own_absence(team):
    absence = absent(team, first=5, last=9, detalle="  Viaje familiar ")

    assert (absence.usuario.username, absence.motivo, absence.detalle) == (
        "tec1", "VACACIONES", "Viaje familiar",
    )
    assert absence.periodo == AwayPeriod(day(5), day(9))
    assert absence.version == 1


def test_without_a_last_day_it_is_a_single_day(team):
    assert absent(team).periodo == AwayPeriod(day(5), day(5))


@pytest.mark.parametrize(
    ("by", "whom", "allowed"),
    [
        ("sup", "tec", True),
        ("sup2", "tec", False),
        ("tec2", "tec", False),
        ("tec", "sup", False),
        ("sup", "tec2", False),
        ("admin", "tec2", True),
        ("admin", "sup", True),
        ("admin", "req", False),
        ("req", "req", False),
    ],
)
def test_who_can_register_for_whom(team, by, whom, allowed):
    if allowed:
        assert absent(team, whom, by=by).usuario_creacion_id == team[by]["id"]
    else:
        assert "usuario_id" in problems(lambda: absent(team, whom, by=by))


@pytest.mark.parametrize("person", [None, 999_999])
def test_nobody_and_a_person_that_does_not_exist_are_rejected(team, person):
    found = problems(lambda: create_absence(person, raw(), actor=user(team, "admin")))

    assert "usuario_id" in found


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"motivo": ""}, "motivo"),
        ({"motivo": "FIESTA"}, "motivo"),
        ({"motivo": None}, "motivo"),
        ({"fecha_inicio": ""}, "fecha_inicio"),
        ({"fecha_inicio": "mañana"}, "fecha_inicio"),
        ({"fecha_fin": "31-31-2026"}, "fecha_fin"),
        ({"jornada": "NOCHE"}, "jornada"),
        ({"detalle": "x" * 301}, "detalle"),
    ],
)
def test_a_wrong_value_is_told_in_its_field(team, changes, field):
    assert list(problems(lambda: absent(team, **changes))) == [field]


@pytest.mark.parametrize(
    ("first", "last", "field"),
    [(5, 4, "fecha_fin"), (-366, -360, "fecha_inicio"), (700, 731, "fecha_fin"), (1, 367, "fecha_fin")],
)
def test_the_dates_have_limits(team, first, last, field):
    assert list(problems(lambda: absent(team, first=first, last=last))) == [field]


def test_the_limits_themselves_are_accepted(team):
    absent(team, first=-365, last=-365)
    absent(team, first=1, last=366)
    absent(team, first=730, last=730)


def test_half_a_day_is_only_for_a_single_day(team):
    assert absent(team, jornada="MANANA").periodo.half
    assert "jornada" in problems(lambda: absent(team, first=8, last=9, jornada="TARDE"))


# --- Una sola ausencia a la vez --------------------------------------------------------------


@pytest.mark.parametrize(("first", "last"), [(5, 9), (1, 5), (9, 12), (6, 7), (1, 20)])
def test_two_absences_of_a_person_never_overlap(team, first, last):
    absent(team, first=5, last=9)

    found = problems(lambda: absent(team, first=first, last=last))

    assert found["fecha_inicio"].startswith("Ya tiene una ausencia registrada del ")
    absent(team, "tec2", first=first, last=last)
    absent(team, first=21, last=22)


def test_the_morning_and_the_afternoon_of_a_day_fit_together(team):
    absent(team, jornada="MANANA")

    assert "fecha_inicio" in problems(lambda: absent(team, jornada="MANANA"))
    assert "fecha_inicio" in problems(lambda: absent(team))
    absent(team, jornada="TARDE")


def test_a_cancelled_absence_frees_its_days(team):
    cancel_absence(absent(team), actor=user(team, "tec"), expected_version=1)
    db.session.commit()

    absent(team)


def test_registering_twice_at_the_same_time_leaves_one(app, team):
    def register():
        create_absence(team["tec"]["id"], raw(), actor=user(team, "tec"))

    outcomes = run_in_threads(app, [register, register], rule_errors=(AbsenceRuleError,))

    assert sorted(outcome == "ok" for outcome in outcomes) == [False, True]
    assert db.session.scalar(db.select(db.func.count(Ausencia.id))) == 1


# --- Corregir y anular -----------------------------------------------------------------------


def test_editing_changes_what_was_sent(team):
    absence = absent(team, first=5, last=9)

    assert update_absence(absence, raw(6, 9), actor=user(team, "sup"), expected_version=1)
    db.session.commit()

    assert absence.periodo.first == day(6)
    assert (absence.version, absence.usuario_modificacion_id) == (2, team["sup"]["id"])


def test_saving_without_changes_does_nothing(team):
    absence = absent(team)

    assert not update_absence(absence, raw(), actor=user(team, "sup"), expected_version=1)
    assert absence.version == 1


def test_editing_cannot_step_on_another_absence(team):
    absent(team, first=5, last=6)
    second = absent(team, first=10, last=11)

    found = problems(
        lambda: update_absence(second, raw(6, 11), actor=user(team, "tec"), expected_version=1)
    )

    assert "fecha_inicio" in found
    # Con sus propios días no choca.
    assert update_absence(second, raw(9, 11), actor=user(team, "tec"), expected_version=1)


def test_an_old_absence_keeps_its_dates_when_only_its_detail_changes(team):
    absence = absent(team, first=-300)
    first = day(-400)
    db.session.execute(update(Ausencia).values(fecha_inicio=first, fecha_fin=first))
    db.session.commit()

    assert update_absence(
        absence, raw(-400, detalle="Con respaldo"), actor=user(team, "tec"), expected_version=1
    )


def test_someone_else_changed_it_meanwhile(team):
    absence = absent(team)
    # Otra persona la cambia después de que esta sesión la leyó.
    with db.engine.begin() as other:
        other.execute(update(Ausencia).values(version=2, detalle="Otro"))

    for change in (
        lambda: update_absence(absence, raw(7), actor=user(team, "tec"), expected_version=1),
        lambda: cancel_absence(absence, actor=user(team, "tec"), expected_version=1),
    ):
        with pytest.raises(AbsenceRuleError, match="Otra persona modificó"):
            change()

        db.session.rollback()


@pytest.mark.parametrize("model", [UsuarioGrupo, GrupoSupervisor])
def test_a_supervisor_who_lost_the_person_meanwhile_cannot_change_it(team, model):
    absence, boss = absent(team), user(team, "sup")
    # Ya leyó a la persona con su grupo; después la sacan de él, o le quitan el grupo al Supervisor.
    assert can_manage_absences_of(boss, absence.usuario)

    with db.engine.begin() as other:
        other.execute(update(model).values(fecha_fin=db.func.now()))

    with pytest.raises(AbsenceRuleError, match="Ya no puedes"):
        update_absence(absence, raw(7), actor=boss, expected_version=1)

    db.session.rollback()


def test_a_cancelled_absence_is_kept_but_no_longer_changes(team):
    absence = absent(team)
    cancel_absence(absence, actor=user(team, "sup"), expected_version=1)
    db.session.commit()

    assert absence.anulada and absence.usuario_anulacion_id == team["sup"]["id"]

    with pytest.raises(AbsenceRuleError, match="ya fue anulada"):
        cancel_absence(absence, actor=user(team, "sup"), expected_version=2)


@pytest.mark.parametrize(
    "values",
    [
        {"fecha_fin": date(2020, 1, 1)},
        {"jornada": "MANANA"},
        {"motivo": "FIESTA"},
        {"detalle": "  "},
        {"fecha_anulacion": db.func.now()},
    ],
)
def test_the_database_also_protects_the_data(team, values):
    absent(team, first=5, last=9)

    with pytest.raises(IntegrityError):
        db.session.execute(update(Ausencia).values(**values))

    db.session.rollback()


# --- Quién ve qué ----------------------------------------------------------------------------


def test_the_sql_conditions_agree_with_the_policies(team, make_user):
    make_user("TECNICO", username="fuera", activo=False)
    old_group = new_group(team, "Grupo cerrado")
    with_supervisor(team, old_group, "sup2")
    with_member(team, old_group, "tec2")
    old_group.deactivate(user(team, "admin"))
    db.session.commit()

    for key in ("tec", "tec2", "sup", "sup2", "admin"):
        absent(team, key, first=-9, last=-8)
        absent(team, key, first=0, last=3)
        cancel_absence(absent(team, key, first=8), actor=user(team, key), expected_version=1)

    db.session.commit()
    everyone = list(db.session.scalars(db.select(User)))
    absences = list(db.session.scalars(db.select(Ausencia)))
    today = day()

    for viewer in everyone:
        managed = set(db.session.scalars(db.select(User.id).where(managed_people_condition(viewer))))
        visible = set(
            db.session.scalars(
                db.select(Ausencia.id)
                .join(Ausencia.usuario)
                .where(visible_absences_condition(viewer, today))
            )
        )

        assert managed == {p.id for p in everyone if can_manage_absences_of(viewer, p)}, viewer.username
        assert visible == {a.id for a in absences if can_view_absence(viewer, a, today)}, viewer.username

    assert len(list_managed_people(user(team, "tec"))) == 1
    assert {p.username for p in list_managed_people(user(team, "sup"))} == {"sup1", "tec1"}
    # El grupo cerrado no le da a nadie a cargo.
    assert {p.username for p in list_managed_people(user(team, "sup2"))} == {"sup2"}


def seen(team, key, page=1, **filters):
    _, rows = list_absences(user(team, key), AbsenceFilters(**filters), day(), page)

    return rows


def test_the_reason_never_reaches_who_does_not_manage_it(team):
    absent(team, motivo="LICENCIA", detalle=SECRET)

    for key, expected in (("tec2", None), ("sup2", None), ("tec", SECRET), ("sup", SECRET), ("admin", SECRET)):
        (row,) = seen(team, key)

        assert (row.detail, row.managed) == (expected, expected is not None), key
        assert row.reason == (None if expected is None else "Licencia médica"), key

    assert seen(team, "req") == []


def test_the_past_ones_are_only_seen_by_who_manages_them(team):
    absent(team, first=-9, last=-8)
    absent(team, "tec2", first=-9, last=-8)

    names = {
        key: [row.person.username for row in seen(team, key, when=PAST)]
        for key in ("tec", "tec2", "sup", "sup2")
    }

    assert names == {"tec": ["tec1"], "tec2": ["tec2"], "sup": ["tec1"], "sup2": []}
    assert seen(team, "admin") == []


def test_the_filters_of_the_list(team):
    absent(team)
    absent(team, "tec2", first=2)
    absent(team, "sup", first=1)

    def names(key="sup", **filters):
        return [row.person.username for row in seen(team, key, **filters)]

    # La que empieza antes, primero.
    assert names() == ["sup1", "tec2", "tec1"]
    assert names(who=MINE) == ["sup1"]
    assert names(who=TEAM) == ["tec1"]
    assert names(who=str(team["group"].id)) == ["tec1"]
    assert names(text="diego so") == ["tec1"]
    assert names(text="100%") == []
    assert names("tec", who=TEAM) == []


# --- Auditoría y avisos ----------------------------------------------------------------------


def test_the_audit_tells_the_days_and_never_the_reason(team):
    absence = absent(team, first=5, last=9, motivo="LICENCIA", detalle=SECRET)
    update_absence(
        absence, raw(5, 8, motivo="PERMISO", detalle="Otra cosa"),
        actor=user(team, "sup"), expected_version=1,
    )
    cancel_absence(absence, actor=user(team, "sup"), expected_version=2)
    db.session.commit()

    entries = [entry for entry in audit_entries() if entry.entidad_tipo == "ausencia"]
    created, changed, cancelled = entries

    assert [entry.accion for entry in entries] == [
        AuditAction.AUSENCIA_REGISTRADA, AuditAction.AUSENCIA_MODIFICADA, AuditAction.AUSENCIA_ANULADA,
    ]
    assert created.detalle == "Diego Soto"
    assert created.valor_nuevo["fecha_fin"] == str(day(9))
    assert changed.valor_nuevo["campos_reservados"] == ["motivo", "detalle"]
    assert (changed.valor_anterior["fecha_fin"], changed.valor_nuevo["fecha_fin"]) == (
        str(day(9)), str(day(8)),
    )
    assert cancelled.actor_usuario_id == team["sup"]["id"]

    everything = json.dumps([[e.valor_anterior, e.valor_nuevo, e.detalle] for e in entries])

    for word in ("LICENCIA", "PERMISO", "Otra cosa", "rodilla"):
        assert word not in everything


def test_the_supervisor_knows_when_someone_of_the_team_will_be_away(team):
    absence = absent(team, motivo="LICENCIA", detalle=SECRET)

    assert notices() == [("sup1", f"Diego Soto tiene una ausencia {absence.periodo.text}.")]


def test_the_person_knows_when_someone_else_touches_their_absence(team):
    absence = absent(team, by="sup")

    assert notices() == [
        ("tec1", f"Marcela Rojas registró una ausencia tuya {absence.periodo.text}.")
    ]

    cancel_absence(absence, actor=user(team, "admin"), expected_version=1)

    assert {name for name, _ in notices()[1:]} == {"tec1", "sup1"}


def test_the_team_is_not_told_what_changes_nothing_for_it(team):
    absence = absent(team)
    update_absence(absence, raw(detalle="Más datos"), actor=user(team, "tec"), expected_version=1)
    absent(team, first=-9, last=-8)
    # Sin Supervisor, no hay a quién avisar.
    absent(team, "tec2")

    assert len(notices()) == 1


# --- Los días --------------------------------------------------------------------------------


class Weekdays:
    """De lunes a viernes, sin feriados."""

    def length(self, first, last):
        days = (first + timedelta(days=n) for n in range((last - first).days + 1))

        return sum(d.weekday() < 5 for d in days)


@pytest.mark.parametrize(
    ("period", "between", "expected"),
    [
        (AwayPeriod(date(2027, 3, 1), date(2027, 3, 12)), (), 10),
        (AwayPeriod(date(2027, 3, 6), date(2027, 3, 7)), (), 0),
        (AwayPeriod(date(2027, 3, 1), date(2027, 3, 1), DayPart.MANANA), (), Decimal("0.5")),
        (AwayPeriod(date(2027, 3, 6), date(2027, 3, 6), DayPart.TARDE), (), 0),
        (AwayPeriod(date(2027, 3, 1), date(2027, 3, 12)), (date(2027, 3, 10), date(2027, 3, 31)), 3),
        (AwayPeriod(date(2027, 3, 1), date(2027, 3, 2)), (date(2027, 3, 3), date(2027, 3, 5)), 0),
    ],
)
def test_only_working_days_count(period, between, expected):
    assert period.days_off(Weekdays(), *between) == expected


def test_a_period_reads_as_a_sentence():
    first = date(2027, 3, 1)

    assert AwayPeriod(first, date(2027, 3, 12)).text == "del 01-03-2027 al 12-03-2027"
    assert AwayPeriod(first, first).text == "el 01-03-2027"
    assert AwayPeriod(first, first, DayPart.MANANA).text == "el 01-03-2027 por la mañana"


def test_the_other_screens_know_who_is_away_now_or_soon(team):
    absent(team, first=-2, last=1)
    absent(team, first=4)
    absent(team, "tec2", first=NOTICE_DAYS)
    absent(team, "sup", first=NOTICE_DAYS + 1)
    cancel_absence(absent(team, "sup2", first=1), actor=user(team, "sup2"), expected_version=1)
    ids = [team[key]["id"] for key in ("tec", "tec2", "sup", "sup2")]

    away = away_people(ids, day())

    assert set(away) == {team["tec"]["id"], team["tec2"]["id"]}
    assert away[team["tec"]["id"]].last == day(1)
    assert len(periods_between(ids, day(), day(30))[team["tec"]["id"]]) == 2
    assert away_people([], day()) == {}
