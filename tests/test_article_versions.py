"""El historial de versiones de los artículos (EVO-04)."""

import pytest

from src.ticketnode.extensions import db
from src.ticketnode.models import Article, ArticleVersion
from tests.ticket_helpers import login


def stored(app) -> list[tuple]:
    with app.app_context():
        versions = db.session.scalars(db.select(ArticleVersion).order_by(ArticleVersion.numero))

        return [(v.numero, v.titulo, v.contenido, v.motivo) for v in versions]


@pytest.fixture()
def article(client, app, make_user, catalog):
    author = make_user("TECNICO", username="autora")
    login(client, author)
    form = {
        "titulo": "Impresora",
        "contenido": "Apagar\nEncender",
        "categoria": catalog["hardware"],
        "visibilidad": "PRIVADO",
    }
    client.post("/knowledge/new", data=form)

    with app.app_context():
        article_id = db.session.scalar(db.select(Article.id))

    def edit(**changes):
        with app.app_context():
            version = db.session.get(Article, article_id).version

        client.post(f"/knowledge/{article_id}/edit", data=form | changes | {"version": version})

    return article_id, edit


def test_each_change_of_text_is_kept_and_an_old_one_can_be_restored(client, app, article, catalog):
    article_id, edit = article
    edit(contenido="Apagar\nEsperar\nEncender", motivo="Faltaba un paso")
    # Cambiar solo la categoría no es una versión: dice lo mismo.
    edit(contenido="Apagar\nEsperar\nEncender", categoria=catalog["networks"])

    assert [v[0] for v in stored(app)] == [1, 2]
    page = client.get(f"/knowledge/{article_id}/versions/2").get_data(as_text=True)
    assert "Agregado:" in page and "Esperar" in page
    assert "Faltaba un paso" in client.get(f"/knowledge/{article_id}/versions").get_data(as_text=True)

    with app.app_context():
        current = db.session.get(Article, article_id).version

    stale = client.post(f"/knowledge/{article_id}/versions/1/restore", data={"version": current - 1})
    assert stale.status_code == 302 and len(stored(app)) == 2
    client.post(f"/knowledge/{article_id}/versions/1/restore", data={"version": current})

    assert stored(app)[-1] == (3, "Impresora", "Apagar\nEncender", "Restaurada la versión 1.")

    with app.app_context():
        assert db.session.get(Article, article_id).categoria_id == catalog["networks"]

    assert client.get(f"/knowledge/{article_id}/versions/9").status_code == 404


def test_only_who_can_edit_sees_the_history(client, app, make_user, article):
    article_id, _edit = article
    client.post("/logout")
    login(client, make_user("TECNICO", username="otra"))

    # El borrador de otra persona no existe para ella.
    assert client.get(f"/knowledge/{article_id}/versions").status_code == 404
    client.post("/logout")
    login(client, make_user("SOLICITANTE", username="ajena"))
    assert client.get(f"/knowledge/{article_id}/versions").status_code == 403
