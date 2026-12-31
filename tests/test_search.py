"""La búsqueda de texto completo de los tickets y el buscador superior (EVO-40)."""

from src.ticketnode.extensions import db
from src.ticketnode.models import Ticket, User
from src.ticketnode.tickets.queries import (
    SORT_RECENT,
    SORT_RELEVANCE,
    TAB_ALL,
    TicketFilters,
    list_tickets,
)
from tests.ticket_helpers import login, make_ticket


def titles(app, user_id, text, sort=SORT_RELEVANCE):
    with app.app_context():
        user = db.session.get(User, user_id)
        page = list_tickets(user, TicketFilters(query_text=text), tab=TAB_ALL, sort=sort)

        return [ticket.titulo for ticket in page.items]


def test_it_finds_word_forms_and_the_solution_and_sorts_by_relevance(app, make_user, catalog):
    user = make_user("TECNICO", username="persona")
    make_ticket(app, catalog, user["id"], title="La impresora no responde")
    make_ticket(app, catalog, user["id"], title="Sin papel", description="Las impresoras del piso")
    other = make_ticket(app, catalog, user["id"], title="Otra cosa")

    with app.app_context():
        db.session.get(Ticket, other).resolucion = "Se cambió el tóner"
        db.session.commit()

    assert titles(app, user["id"], "impresoras") == ["La impresora no responde", "Sin papel"]
    assert titles(app, user["id"], "impresoras", SORT_RECENT) == ["Sin papel", "La impresora no responde"]
    # La resolución, sin la tilde; y una parte de una palabra, como antes.
    assert titles(app, user["id"], "toner") == ["Otra cosa"]
    assert titles(app, user["id"], "impres") == ["Sin papel", "La impresora no responde"]


def test_the_listing_orders_by_relevance_only_while_searching(client, app, make_user, catalog):
    login(client, make_user("TECNICO", username="persona"))

    assert "Más relevantes" not in client.get("/tickets").get_data(as_text=True)
    page = client.get("/tickets?q=algo").get_data(as_text=True)
    assert "Más relevantes" in page
    assert 'value="recientes"' in page
    assert client.get("/tickets?orden=relevancia").status_code == 200


def test_the_search_page_shows_each_person_only_what_they_can_see(client, app, make_user, catalog):
    other = make_user("SOLICITANTE", username="ajena")
    make_ticket(app, catalog, other["id"], requester_ids=(other["id"],), title="Teclado roto")
    login(client, make_user("SOLICITANTE", username="persona"))

    page = client.get("/search?q=teclado").get_data(as_text=True)
    assert "Sin resultados" in page
    assert "Teclado roto" not in page
    assert client.get("/search").status_code == 200

    client.post("/logout")
    login(client, make_user("TECNICO", username="tecnica"))
    page = client.get("/search?q=teclado").get_data(as_text=True)
    assert "Teclado roto" in page
    assert 'id="search-tickets"' in page
