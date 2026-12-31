"""«Hay novedades» en el ticket, en un navegador de verdad: escritorio y celular, claro y oscuro."""

import pytest

from src.ticketnode.extensions import db
from src.ticketnode.models import Ticket, User
from src.ticketnode.tickets.comments import add_comment
from tests import test_browser
from tests.demo_data import DEMO_PASSWORD
from tests.test_browser import expect, inspect, open_page, sign_in
from tests.test_browser_productivity import ask_for_news
from tests.test_pages_smoke import ROLE_USERS

browser = test_browser.browser
live_server = test_browser.live_server


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("width", [1280, 390])
def test_the_notice_appears_and_reloads(app, seeded, live_server, browser, width, scheme):
    with app.app_context():
        number = db.session.scalar(
            db.select(Ticket.public_id).where(Ticket.fecha_cierre.is_(None)).limit(1)
        )

    page, problems = open_page(browser, live_server)
    page.set_viewport_size({"width": width, "height": 844})
    page.emulate_media(color_scheme=scheme, reduced_motion="reduce")
    sign_in(page, ROLE_USERS["TECNICO"], DEMO_PASSWORD)
    page.goto(f"/tickets/{number}")
    notice = page.locator(".news-notice")
    ask_for_news(page)
    expect(notice).to_be_hidden()

    with app.app_context():
        ticket = db.session.scalar(db.select(Ticket).where(Ticket.public_id == number))
        author = db.session.scalar(
            db.select(User).where(User.username == ROLE_USERS["SUPERVISOR"])
        )
        add_comment(ticket, actor=author, content="Ya lo revisé en terreno.", kind="PUBLICO")
        db.session.commit()

    ask_for_news(page)
    expect(notice).to_contain_text("Hay novedades")
    assert {key: value for key, value in inspect(page).items() if value} == {}

    notice.get_by_role("button", name="Recargar").click()
    expect(page.get_by_text("Ya lo revisé en terreno.").first).to_be_visible()
    expect(notice).to_be_hidden()
    assert problems.errors == []
