"""Guías paso a paso y runbooks de diagnóstico (EVO-03)."""

from src.ticketnode.extensions import db
from src.ticketnode.knowledge.markup import TEMPLATES, blocks, plain_article
from src.ticketnode.models import Article, ArticleVisibility
from tests.ticket_helpers import login


def test_the_markup_is_only_headings_and_code():
    content = "## Pasos\nReinicia <b>todo</b>\n```\nipconfig /all\n## no es título\n```\nListo"

    assert blocks(content) == [
        ("heading", "Pasos"),
        ("text", "Reinicia <b>todo</b>"),
        ("code", "ipconfig /all\n## no es título"),
        ("text", "Listo"),
    ]
    assert blocks("```\nsin cerrar") == [("code", "sin cerrar")]
    assert plain_article("## Pasos\n```\nping\n```") == "Pasos ping"


def test_a_runbook_is_private_and_its_commands_can_be_copied(client, app, make_user, catalog):
    login(client, make_user("SUPERVISOR", username="jefa"))
    page = client.get("/knowledge/new?tipo=runbook").get_data(as_text=True)
    assert "## Síntomas" in page and "No escribas contraseñas" in page

    form = {
        "tipo": "RUNBOOK",
        "titulo": "Sin red",
        "contenido": TEMPLATES["RUNBOOK"] + '\n```\nping "servidor" <1>\n```',
        "categoria": catalog["networks"],
        "visibilidad": "PUBLICO",
        "publicar": "1",
    }
    refused = client.post("/knowledge/new", data=form).get_data(as_text=True)
    assert "Un runbook es siempre privado" in refused

    client.post("/knowledge/new", data=form | {"visibilidad": "PRIVADO"})

    with app.app_context():
        article = db.session.scalar(db.select(Article))
        assert (article.tipo, article.visibilidad) == ("RUNBOOK", "PRIVADO")
        number = article.id

    page = client.get(f"/knowledge/{number}").get_data(as_text=True)
    assert 'class="article-body__heading">Síntomas' in page
    assert 'data-copy="ping &#34;servidor&#34; &lt;1&gt;"' in page
    assert "Runbook de diagnóstico" in page

    client.post("/logout")
    login(client, make_user("SOLICITANTE", username="ajena"))
    assert client.get(f"/knowledge/{number}").status_code == 404


def test_restoring_a_public_version_of_a_runbook_keeps_it_private(client, app, make_user, catalog):
    login(client, make_user("SUPERVISOR", username="jefa"))
    form = {"titulo": "Red", "contenido": "Uno", "categoria": catalog["networks"]}
    client.post("/knowledge/new", data=form | {"visibilidad": "PUBLICO"})

    with app.app_context():
        number = db.session.scalar(db.select(Article.id))

    client.post(
        f"/knowledge/{number}/edit",
        data=form | {"contenido": "Dos", "visibilidad": "PRIVADO", "tipo": "RUNBOOK", "version": 1},
    )
    client.post(f"/knowledge/{number}/versions/1/restore", data={"version": 2})

    with app.app_context():
        article = db.session.get(Article, number)
        assert (article.contenido, article.visibilidad) == ("Uno", ArticleVisibility.PRIVADO)
