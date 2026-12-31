"""El historial de un artículo en un navegador de verdad: escritorio y celular, claro y oscuro."""

import pytest

from src.ticketnode.extensions import db
from src.ticketnode.knowledge.service import update_article
from src.ticketnode.models import Article, User
from src.ticketnode.seeds.demo_articles import seed_demo_articles
from tests import test_browser
from tests.demo_data import DEMO_PASSWORD
from tests.test_browser import expect, inspect, open_page, sign_in
from tests.test_pages_smoke import ROLE_USERS

browser = test_browser.browser
live_server = test_browser.live_server


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("width", [1280, 390])
def test_the_history_and_the_restore_pass_the_checks(app, seeded, live_server, browser, width, scheme):
    with app.app_context():
        seed_demo_articles()
        article = db.session.scalar(db.select(Article).order_by(Article.id).limit(1))
        author = db.session.scalar(db.select(User).where(User.username == ROLE_USERS["SUPERVISOR"]))
        update_article(
            article,
            actor=author,
            expected_version=article.version,
            title=article.titulo,
            content=article.contenido + "\nUn paso nuevo.",
            category_id=article.categoria_id,
            visibility=article.visibilidad,
        )
        db.session.commit()
        number = article.id

    page, problems = open_page(browser, live_server)
    page.set_viewport_size({"width": width, "height": 844})
    page.emulate_media(color_scheme=scheme, reduced_motion="reduce")
    sign_in(page, ROLE_USERS["SUPERVISOR"], DEMO_PASSWORD)

    for path in (f"/knowledge/{number}/versions", f"/knowledge/{number}/versions/2"):
        page.goto(path)
        assert {key: value for key, value in inspect(page).items() if value} == {}

    page.goto(f"/knowledge/{number}/versions")
    page.get_by_role("link", name="Restaurar la versión 1").click()
    expect(page.get_by_role("button", name="Restaurar", exact=True)).to_be_visible()
    assert {key: value for key, value in inspect(page).items() if value} == {}
    page.get_by_role("button", name="Restaurar", exact=True).click()
    expect(page.get_by_text("vuelve a decir lo de la versión 1")).to_be_visible()
    assert problems.errors == []
