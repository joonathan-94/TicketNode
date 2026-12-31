"""«Hay novedades» en el detalle de un ticket (EVO-41)."""

from src.ticketnode.auth.session import SESSION_ACTIVITY_KEY
from tests.ticket_helpers import login, make_ticket


def latest(client, number) -> int:
    response = client.get(f"/tickets/{number}/news")
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"

    return response.get_json()["latest"]


def test_each_person_hears_only_about_what_they_can_see(client, app, make_user, catalog):
    owner = make_user("SOLICITANTE", username="duena")
    technician = make_user("TECNICO", username="tecnica")
    number = make_ticket(app, catalog, technician["id"], requester_ids=(owner["id"],))
    seen = {}

    for kind in ("INTERNO", "PUBLICO"):
        for user in (owner, technician):
            login(client, user)
            seen.setdefault(user["id"], []).append(latest(client, number))
            client.post("/logout")

        login(client, technician)
        client.post(f"/tickets/{number}/comments", data={"tipo": kind, "contenido": "Hola"})
        client.post("/logout")

    login(client, owner)
    seen[owner["id"]].append(latest(client, number))
    before_note, after_note, after_public = seen[owner["id"]]

    assert after_note == before_note
    assert after_public > after_note
    assert seen[technician["id"]][1] > seen[technician["id"]][0]


def test_asking_is_not_activity_and_needs_access_to_the_ticket(client, app, make_user, catalog):
    technician = make_user("TECNICO", username="tecnica")
    number = make_ticket(app, catalog, technician["id"])
    login(client, technician)

    with client.session_transaction() as session:
        session[SESSION_ACTIVITY_KEY] = before = session[SESSION_ACTIVITY_KEY] - 60

    latest(client, number)

    with client.session_transaction() as session:
        assert session[SESSION_ACTIVITY_KEY] == before

    client.post("/logout")
    login(client, make_user("SOLICITANTE", username="ajena"))
    assert client.get(f"/tickets/{number}/news").status_code == 404
