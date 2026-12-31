"""Los textos de la ayuda que cambia el Administrador (EVO-06; RN-282 a RN-284)."""

import re

import pytest

from src.ticketnode.extensions import db
from src.ticketnode.help import TOPICS
from src.ticketnode.knowledge.queries import manage_articles, visible_articles_condition
from src.ticketnode.models import AdminAuditLog, Article, ArticleVersion, User
from src.ticketnode.security import can_edit_article, can_view_article
from tests.ticket_helpers import login

TIP = "/admin/help/tickets/por-numero-o-por-palabra"
FACTORY = "Escribe #12 o palabras del problema"


@pytest.fixture()
def admin(client, make_user, seeded_catalogs):
    user = make_user("ADMINISTRADOR", username="editora")
    login(client, user)

    return user


def shown(client, topic="tickets") -> str:
    """El tema tal como lo recibe el panel «?»."""
    page = client.get(f"/help?tema={topic}").get_data(as_text=True)
    section = re.search(r"<section[^>]*data-help-content>.*?</section>", page, re.DOTALL)

    return section.group(0) if section else ""


def seen_by(client, make_user, role, topic="tickets") -> str:
    client.post("/logout")
    login(client, make_user(role, username=f"lee_{role.lower()}"))

    return shown(client, topic)


def edit(client, url=TIP, version=0, **changes):
    form = {"titulo": "Busca así", "texto": "Con el número <b>o</b> la sede.", "version": version}

    return client.post(f"{url}/edit", data=form | changes, follow_redirects=True).get_data(as_text=True)


def test_the_keys_of_the_factory_tips_are_unique_and_never_a_number():
    for topic in TOPICS:
        keys = [tip.key for tip in topic.tips]

        assert len(set(keys)) == len(keys), topic.key
        assert all(key and not key.isdigit() and len(key) <= 80 for key in keys)


def test_a_changed_tip_replaces_the_factory_one_and_can_go_back(client, app, make_user, admin):
    assert "El consejo se guardó" in edit(client)
    page = shown(client)
    assert "Busca así" in page and "&lt;b&gt;" in page and FACTORY not in page

    with app.app_context():
        assert db.session.scalars(db.select(ArticleVersion.motivo).order_by(ArticleVersion.numero)).all() == [
            "Texto original.",
            None,
        ]

    # Con la versión que ya no es, no se pisa nada.
    assert "no se guardó nada" in edit(client, version=0, texto="Otro")
    client.post(f"{TIP}/reset", data={"version": 2})
    assert FACTORY in shown(client)

    # Y desde el historial se recupera lo escrito.
    client.post(f"{TIP}/versions/2/restore", data={"version": 3})
    assert "Busca así" in seen_by(client, make_user, "SOLICITANTE")

    with app.app_context():
        events = db.session.scalars(db.select(AdminAuditLog).where(AdminAuditLog.entidad_tipo == "ayuda"))
        assert len(events.all()) == 3


def test_writing_the_factory_text_is_going_back_to_it(client, app, admin):
    edit(client)
    tip = next(t for topic in TOPICS if topic.key == "tickets" for t in topic.tips)
    edit(client, version=2, titulo=tip.title, texto=tip.text)

    with app.app_context():
        assert db.session.scalar(db.select(Article.publicado)) is False


def test_a_tip_can_be_hidden_without_changing_it(client, make_user, admin):
    client.post(f"{TIP}/hide", data={"version": 0})
    assert FACTORY not in shown(client)
    # Doble clic, o una pantalla vieja: no hace nada.
    client.post(f"{TIP}/show", data={"version": 0})
    assert FACTORY not in shown(client)
    client.post(f"{TIP}/show", data={"version": 2})
    assert FACTORY in seen_by(client, make_user, "SOLICITANTE")


def test_an_added_tip_reaches_only_its_audience(client, app, make_user, admin):
    form = {"titulo": "Horario de soporte", "texto": "De 9 a 18.", "audiencia": "TECNICO"}
    client.post("/admin/help/tickets/new", data=form)
    assert "Horario de soporte" not in shown(client)
    assert "Horario de soporte" in seen_by(client, make_user, "TECNICO")
    assert "Horario de soporte" not in seen_by(client, make_user, "SOLICITANTE")
    client.post("/logout")
    login(client, admin)

    with app.app_context():
        number = db.session.scalar(db.select(Article.id))

    # Cambiar solo quién lo ve no es otra versión.
    edit(client, f"/admin/help/tickets/{number}", version=1, **(form | {"audiencia": "SOLICITANTE"}))
    assert "Horario de soporte" in shown_after(client, make_user)

    with app.app_context():
        assert db.session.scalar(db.select(db.func.count()).select_from(ArticleVersion)) == 1


def shown_after(client, make_user) -> str:
    client.post("/logout")
    login(client, make_user("SOLICITANTE", username="otra_persona"))

    return shown(client)


def test_a_staff_topic_cannot_be_written_for_the_requesters(client, app, admin):
    page = client.get("/admin/help/reportes/new").get_data(as_text=True)
    assert 'value="PERSONAL"' in page and 'value="SOLICITANTE"' not in page
    form = {"titulo": "Hola", "texto": "Hola", "audiencia": "SOLICITANTE"}
    assert "Elige quién lo ve" in client.post("/admin/help/reportes/new", data=form).get_data(as_text=True)

    with app.app_context():
        assert db.session.scalar(db.select(Article)) is None


def test_the_help_is_not_an_article_of_the_knowledge_base(client, app, admin):
    edit(client)

    with app.app_context():
        article = db.session.scalar(db.select(Article))
        user = db.session.scalar(db.select(User).where(User.username == "editora"))
        number = article.id

        assert not can_view_article(user, article) and not can_edit_article(user, article)
        assert db.session.scalar(db.select(Article).where(visible_articles_condition(user))) is None
        assert manage_articles(user).total == 0

    assert client.get(f"/knowledge/{number}").status_code == 404
    assert client.get(f"/knowledge/{number}/versions").status_code == 404
    form = {"titulo": "X", "contenido": "X", "tipo": "AYUDA", "visibilidad": "PRIVADO", "categoria": 1}
    client.post("/knowledge/new", data=form)

    with app.app_context():
        assert db.session.scalar(db.select(db.func.count()).select_from(Article)) == 1


@pytest.mark.parametrize("role", ["SOLICITANTE", "TECNICO", "SUPERVISOR"])
def test_only_the_administrator_changes_the_help(client, make_user, seeded_catalogs, role):
    login(client, make_user(role, username="curiosa"))

    assert client.get("/admin/help").status_code == 403
    assert client.post(f"{TIP}/hide", data={"version": 0}).status_code == 403
    assert "/admin/help" not in client.get("/help").get_data(as_text=True)


def test_what_does_not_exist_is_a_404(client, admin):
    for path in ("/admin/help/nada/new", "/admin/help/tickets/nada/edit", f"{TIP}/versions", "/admin/help/tickets/99/edit"):
        assert client.get(path).status_code == 404, path
