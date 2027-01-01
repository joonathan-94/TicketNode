"""Los turnos de soporte (docs/06, RN-296)."""

from datetime import date, time

import pytest

from src.ticketnode.extensions import db
from src.ticketnode.groups.shifts import (
    ShiftInvalid,
    add_replacement,
    on_duty,
    save_shift,
    upcoming,
)
from src.ticketnode.models import Grupo, Turno, UsuarioGrupo
from src.ticketnode.sla.work_calendar import resolve_work_calendar
from src.ticketnode.tickets.service import create_ticket
from tests.ticket_helpers import login, person

# Un lunes sin feriados.
MONDAY = date(2031, 3, 3)
ALL_WEEK = [1, 2, 3, 4, 5, 6, 7]


@pytest.fixture()
def team(make_user):
    return {
        name: make_user(role, username=name)
        for name, role in (
            ("adm", "ADMINISTRADOR"),
            ("sup", "SUPERVISOR"),
            ("uno", "TECNICO"),
            ("dos", "TECNICO"),
            ("ana", "SOLICITANTE"),
        )
    }


@pytest.fixture()
def group(app, team):
    app.config["SHIFTS_ENABLED"] = True

    with app.app_context():
        made = Grupo(nombre="Redes", reparto_automatico=True, reparto_por_turnos=True)
        db.session.add(made)
        db.session.flush()
        db.session.add_all(
            UsuarioGrupo(grupo_id=made.id, usuario_id=team[name]["id"]) for name in ("uno", "dos")
        )
        db.session.commit()
        return made.id


def members(team):
    return [person(team[name]["id"]) for name in ("uno", "dos")]


@pytest.fixture()
def shift(app, team, group):
    def _shift(*names, **data):
        with app.app_context():
            raw = {
                "nombre": "Tarde",
                "dias_semana": ALL_WEEK,
                "hora_inicio": "18:00",
                "hora_fin": "00:00",
                "personas": [team[name]["id"] for name in names or ("uno",)],
            } | data
            made = save_shift(
                None, db.session.get(Grupo, group), raw, members(team), actor=person(team["adm"]["id"])
            )
            db.session.commit()
            return made.id

    return _shift


def duty(app, group, day, hour):
    with app.app_context():
        moment = resolve_work_calendar().clock.at(day, time(*divmod(hour, 100)))

        return on_duty(group, moment)


def assigned(app, catalog, team, group):
    with app.app_context():
        ticket = create_ticket(
            actor=person(team["ana"]["id"]),
            title="Sin red",
            description="Se cayó.",
            category_id=catalog["hardware"],
            priority_id=catalog["medium"],
            group_id=group,
        )
        db.session.commit()
        db.session.refresh(ticket)

        return [a.tecnico_id for a in ticket.tecnicos_vigentes]


def test_a_shift_covers_its_hours_and_may_cross_midnight(app, team, group, shift):
    shift("uno")
    shift("dos", nombre="Noche", dias_semana=[1], hora_inicio="22:00", hora_fin="06:00")
    uno, dos = team["uno"]["id"], team["dos"]["id"]

    assert duty(app, group, MONDAY, 1759) == set()
    assert duty(app, group, MONDAY, 1800) == {uno}
    assert duty(app, group, MONDAY, 2300) == {uno, dos}
    # El de la noche del lunes sigue el martes de madrugada.
    assert duty(app, group, date(2031, 3, 4), 559) == {dos}
    assert duty(app, group, date(2031, 3, 4), 600) == set()


def test_the_rotation_takes_turns_by_week(app, team, group, shift):
    shift("uno", "dos", rota_cada="1", fecha_inicio=str(MONDAY), orden={})
    got = [duty(app, group, date(2031, 3, day), 1900) for day in (3, 9, 10, 17)]
    uno, dos = team["uno"]["id"], team["dos"]["id"]

    assert got == [{uno}, {uno}, {dos}, {uno}]


def test_a_replacement_covers_one_day(app, team, group, shift):
    shift_id = shift("uno")

    with app.app_context():
        raw = {
            "fecha": str(MONDAY),
            "titular_id": str(team["uno"]["id"]),
            "reemplazo_id": str(team["dos"]["id"]),
        }
        turno = db.session.get(Turno, shift_id)
        actor = person(team["adm"]["id"])
        add_replacement(turno, raw, members(team), actor=actor, today=MONDAY)
        db.session.commit()

        with pytest.raises(ShiftInvalid):
            add_replacement(turno, raw, members(team), actor=actor, today=MONDAY)

        assert [p.id for p in upcoming(group, MONDAY, 2)[0].people] == [team["dos"]["id"]]

    assert duty(app, group, MONDAY, 1900) == {team["dos"]["id"]}
    assert duty(app, group, date(2031, 3, 4), 1900) == {team["uno"]["id"]}


@pytest.mark.parametrize("case", ["switch", "group", "empty"])
def test_without_the_three_conditions_nothing_changes(app, catalog, team, group, shift, case):
    if case != "empty":
        shift("uno", dias_semana=[1], hora_inicio="00:00", hora_fin="00:01")

    if case == "switch":
        app.config["SHIFTS_ENABLED"] = False

    if case == "group":
        with app.app_context():
            db.session.get(Grupo, group).reparto_por_turnos = False
            db.session.commit()

    assert duty(app, group, MONDAY, 1200) is None
    # Reparte entre todo el grupo, como antes.
    got = [assigned(app, catalog, team, group)[0] for _ in range(2)]
    assert sorted(got) == sorted([team["uno"]["id"], team["dos"]["id"]])


def test_only_who_is_on_duty_receives(app, catalog, team, group, shift):
    # De lunes a domingo, las 24 horas.
    shift("dos", hora_inicio="00:00", hora_fin="00:00", cubre_feriados=True)

    assert [assigned(app, catalog, team, group) for _ in range(2)] == [[team["dos"]["id"]]] * 2


@pytest.mark.parametrize(
    "data",
    [{"hora_inicio": "25:00"}, {"dias_semana": []}, {"personas": []}, {"rota_cada": "1"}],
)
def test_a_shift_needs_days_hours_and_people(shift, data):
    with pytest.raises(ShiftInvalid):
        shift("uno", **data)


def test_the_screens_exist_only_when_switched_on(app, client, team, group):
    login(client, team["sup"])
    # No es responsable del grupo.
    assert client.get(f"/groups/{group}/shifts").status_code == 404
    client.post("/logout")
    login(client, team["adm"])

    response = client.post(
        f"/groups/{group}/shifts/new",
        data={
            "nombre": "Tarde",
            "dias_semana": ["1", "2"],
            "hora_inicio": "18:00",
            "hora_fin": "00:00",
            "personas": [str(team["uno"]["id"])],
        },
        follow_redirects=True,
    )
    assert "Próximos siete días" in response.get_data(as_text=True)
    assert "Turnos" in client.get(f"/groups/{group}").get_data(as_text=True)

    with app.app_context():
        shift_id = db.session.query(Turno.id).scalar()

    page = client.get(f"/groups/{group}/shifts/{shift_id}/edit").get_data(as_text=True)
    assert 'value="18:00"' in page
    client.post(
        f"/groups/{group}/shifts/{shift_id}/edit",
        data={
            "nombre": "Noche",
            "dias_semana": ["1"],
            "hora_inicio": "22:00",
            "hora_fin": "06:00",
            "personas": [str(team["uno"]["id"]), str(team["dos"]["id"])],
        },
    )
    assert "Noche" in client.get(f"/groups/{group}/shifts").get_data(as_text=True)
    client.post(f"/groups/{group}/shifts/{shift_id}/remove")
    assert "no tiene turnos" in client.get(f"/groups/{group}/shifts").get_data(as_text=True)

    app.config["SHIFTS_ENABLED"] = False
    assert client.get(f"/groups/{group}/shifts").status_code == 404
    assert "bi-clock-history" not in client.get(f"/groups/{group}").get_data(as_text=True)
