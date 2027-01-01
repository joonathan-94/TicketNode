"""El reparto automático de un grupo (docs/06, RN-295)."""

from concurrent.futures import ThreadPoolExecutor

import pytest

from src.ticketnode.extensions import db
from src.ticketnode.formatting import local_day
from src.ticketnode.models import Ausencia, Grupo, Notificacion, UsuarioGrupo
from src.ticketnode.sla.periods import current_time
from src.ticketnode.tickets.service import create_ticket
from src.ticketnode.workload.balancing import candidates
from tests.ticket_helpers import login, person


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
    with app.app_context():
        made = Grupo(nombre="Redes", reparto_automatico=True)
        db.session.add(made)
        db.session.flush()
        db.session.add_all(
            UsuarioGrupo(grupo_id=made.id, usuario_id=team[name]["id"]) for name in ("uno", "dos")
        )
        db.session.commit()
        return made.id


def new_ticket(app, catalog, team, group_id):
    """Quién quedó asignado."""
    with app.app_context():
        ticket = create_ticket(
            actor=person(team["ana"]["id"]),
            title="Sin red",
            description="Se cayó.",
            category_id=catalog["hardware"],
            priority_id=catalog["medium"],
            group_id=group_id,
        )
        db.session.commit()
        db.session.refresh(ticket)

        return [a.tecnico_id for a in ticket.tecnicos_vigentes]


def away(app, team, *names):
    with app.app_context():
        today = local_day(current_time())

        for name in names:
            db.session.add(
                Ausencia(
                    usuario_id=team[name]["id"],
                    fecha_inicio=today,
                    fecha_fin=today,
                    motivo="VACACIONES",
                    usuario_creacion_id=team[name]["id"],
                )
            )

        db.session.commit()


def test_each_ticket_goes_to_who_has_fewer(app, catalog, team, group):
    got = [new_ticket(app, catalog, team, group)[0] for _ in range(4)]

    assert sorted(got) == sorted([team["uno"]["id"], team["dos"]["id"]] * 2)
    assert got[0] != got[1]


def test_who_is_away_is_skipped(app, catalog, team, group):
    away(app, team, "uno")

    assert [new_ticket(app, catalog, team, group) for _ in range(2)] == [[team["dos"]["id"]]] * 2


def test_with_nobody_available_it_stays_in_the_group_and_says_so(app, catalog, team, group):
    away(app, team, "uno", "dos")

    assert new_ticket(app, catalog, team, group) == []

    with app.app_context():
        told = db.session.query(Notificacion).filter_by(usuario_id=team["sup"]["id"]).one()
        assert "Nadie estaba disponible" in told.mensaje


def test_a_group_that_does_not_share_out_stays_as_before(app, catalog, team, group):
    with app.app_context():
        db.session.get(Grupo, group).reparto_automatico = False
        db.session.commit()

    assert new_ticket(app, catalog, team, group) == []

    with app.app_context():
        assert db.session.query(Notificacion).filter_by(usuario_id=team["sup"]["id"]).count() == 0


def test_tickets_at_the_same_time_are_shared_too(app, catalog, team, group):
    with ThreadPoolExecutor(max_workers=4) as pool:
        got = list(pool.map(lambda _: new_ticket(app, catalog, team, group)[0], range(4)))

    assert sorted(got) == sorted([team["uno"]["id"], team["dos"]["id"]] * 2)


def test_the_administrator_turns_it_on_and_sees_who_is_next(app, client, team, group):
    login(client, team["adm"])
    client.post(f"/groups/{group}/edit", data={"nombre": "Redes"})

    assert "Reparto automático" not in client.get(f"/groups/{group}").get_data(as_text=True)

    client.post(f"/groups/{group}/edit", data={"nombre": "Redes", "reparto_automatico": "y"})

    assert "Reparto automático" in client.get(f"/groups/{group}").get_data(as_text=True)

    with app.app_context():
        assert len(candidates(group, local_day(current_time()))) == 2
