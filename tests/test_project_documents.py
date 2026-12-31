"""Los documentos de un proyecto y sus versiones (EVO-56; docs/06, RN-243 a RN-245)."""

import pytest
from sqlalchemy.exc import IntegrityError

from src.ticketnode.extensions import db
from src.ticketnode.models import DocumentoProyecto, DocumentoVersion
from src.ticketnode.models.documento_proyecto import (
    MAX_DOCUMENT_CONTENT_LENGTH,
    DocumentVersionImmutableError,
)
from src.ticketnode.projects.base import ProjectDataError, ProjectRuleError
from src.ticketnode.projects.documents import (
    OUTLINES,
    create_document,
    document_counts,
    document_versions,
    get_document,
    get_version,
    list_documents,
    recover_version,
    set_document_archived,
    update_document,
)
from src.ticketnode.projects.history import describe
from src.ticketnode.projects.service import ACTIONS, change_state, delete_project
from src.ticketnode.security import can_archive_document, can_contribute
from tests import group_helpers, project_helpers
from tests.project_helpers import new_project, team_project, who
from tests.task_helpers import event_names, events, load_project
from tests.test_pages_smoke import QueryCounter
from tests.ticket_helpers import login, plain_text, run_in_threads, text

people = group_helpers.people
team = project_helpers.team


@pytest.fixture()
def ctx(app, team):
    with app.app_context():
        yield team


@pytest.fixture()
def private(app, team):
    """El proyecto privado de Diego (`tec`), con Valentina (`tec2`) como Miembro."""
    with app.app_context():
        return new_project(team, "tec", members=("tec2",)).public_id


def words(**changes) -> dict:
    return {"tipo": "ACTA", "titulo": "Reunión de partida", "contenido": "## Acuerdos\n- Uno", **changes}


def write(team, project, by="tec", **changes) -> DocumentoProyecto:
    document = create_document(project, words(**changes), actor=who(team, by))
    db.session.commit()

    return document


def rewrite(team, document, by="tec", version=None, **changes) -> bool:
    raw = {"tipo": document.tipo, "titulo": document.titulo, "contenido": document.contenido}
    changed = update_document(
        document, raw | changes, actor=who(team, by), expected_version=version or document.version
    )
    db.session.commit()

    return changed


# --- Escribir y corregir ----------------------------------------------------------------------


def test_every_save_keeps_a_whole_version(ctx, private):
    project = load_project(private)
    document = write(ctx, project, contenido=" Uno\r\nDos ")
    assert (document.numero, document.version, document.contenido) == (1, 1, "Uno\nDos")

    assert rewrite(ctx, document, "tec2", contenido="Tres", tipo="OTRO")
    assert not rewrite(ctx, document)

    assert [(v.numero, v.usuario.username) for v in document_versions(document)] == [
        (2, ctx["tec2"]["username"]),
        (1, ctx["tec"]["username"]),
    ]
    assert [get_version(document, n).contenido for n in (1, 2)] == ["Uno\nDos", "Tres"]
    assert get_version(document, 3) is None
    assert event_names(project) == ["DOCUMENTO_CREADO", "DOCUMENTO_MODIFICADO"]
    assert describe(events(project)[-1]) == ["Documento: Reunión de partida", "Tipo: Acta → Otro"]


def test_the_numbers_are_of_each_project(ctx, private):
    project, other = load_project(private), new_project(ctx, "tec", nombre="Otro")

    assert [write(ctx, p).numero for p in (project, project, other)] == [1, 2, 1]
    assert get_document(other, 2) is None


@pytest.mark.parametrize(
    ("change", "field"),
    [
        ({"tipo": "RECETA"}, "tipo"),
        ({"tipo": None}, "tipo"),
        ({"titulo": "  "}, "titulo"),
        ({"titulo": "x" * 201}, "titulo"),
        ({"contenido": " \n "}, "contenido"),
        ({"contenido": "x" * (MAX_DOCUMENT_CONTENT_LENGTH + 1)}, "contenido"),
    ],
)
def test_what_is_missing_is_told_with_its_field(ctx, private, change, field):
    with pytest.raises(ProjectDataError) as error:
        create_document(load_project(private), words(**change), actor=who(ctx, "tec"))

    assert set(error.value.problems) == {field}


def test_two_people_at_once_never_lose_a_text(app, team, private):
    """La que llega tarde se entera, y si insiste las dos quedan guardadas."""
    with app.app_context():
        write(team, load_project(private))

    def save(key, content):
        def run():
            document = get_document(load_project(private), 1)
            update_document(
                document, words(contenido=content), actor=who(team, key), expected_version=1
            )

        return run

    outcomes = run_in_threads(
        app, [save("tec", "De Diego"), save("tec2", "De Valentina")], (ProjectRuleError,)
    )
    assert outcomes.count("ok") == 1
    assert "guardó otra versión mientras escribías" in next(o for o in outcomes if o != "ok")

    with app.app_context():
        document = get_document(load_project(private), 1)
        assert (document.version, len(document_versions(document))) == (2, 2)


def test_it_decides_with_what_is_saved_and_not_with_what_it_had_read(app, ctx, private):
    document = write(ctx, load_project(private))
    assert document.activo and document.version == 1

    def archive():
        other = get_document(load_project(private), 1)
        set_document_archived(other, True, actor=who(ctx, "tec"))

    assert run_in_threads(app, [archive], (ProjectRuleError,)) == ["ok"]

    with pytest.raises(ProjectRuleError, match="archivado"):
        update_document(
            document, words(contenido="Tarde"), actor=who(ctx, "tec"), expected_version=1
        )


def test_recovering_an_old_version_is_a_new_one(ctx, private):
    project = load_project(private)
    document = write(ctx, project)
    rewrite(ctx, document, contenido="Todo distinto", titulo="Otro título")

    assert recover_version(document, 1, actor=who(ctx, "tec2"))
    db.session.commit()
    assert (document.version, document.titulo, document.contenido) == (
        3,
        "Reunión de partida",
        "## Acuerdos\n- Uno",
    )
    assert describe(events(project)[-1]) == [
        "Documento: Otro título → Reunión de partida",
        "Recuperó la versión: 1",
    ]
    assert not recover_version(document, 1, actor=who(ctx, "tec"))

    with pytest.raises(ProjectRuleError):
        recover_version(document, 9, actor=who(ctx, "tec"))


def test_archiving_hides_it_and_does_not_touch_its_versions(ctx, private):
    project = load_project(private)
    document = write(ctx, project)
    set_document_archived(document, True, actor=who(ctx, "tec"))
    db.session.commit()

    assert (document.version, document_counts(project)) == (1, {True: 0, False: 1})
    assert list_documents(project, 1).items == []
    assert list_documents(project, 1, archived=True).items == [document]

    for forbidden in (
        lambda: set_document_archived(document, True, actor=who(ctx, "tec")),
        lambda: recover_version(document, 1, actor=who(ctx, "tec")),
    ):
        with pytest.raises(ProjectRuleError):
            forbidden()

    set_document_archived(document, False, actor=who(ctx, "tec"))
    assert event_names(project)[-2:] == ["DOCUMENTO_ARCHIVADO", "DOCUMENTO_RESTAURADO"]


def test_it_is_searched_by_its_title_and_its_text(ctx, private):
    project = load_project(private)
    minutes = write(ctx, project, contenido="Se habló de la conexión de la bodega")
    manual = write(ctx, project, tipo="MANUAL", titulo="Puesta en marcha")

    def found(**filters):
        return [d.titulo for d in list_documents(project, 1, **filters).items]

    assert found() == [manual.titulo, minutes.titulo]
    # Sin tildes y en plural, como la base de conocimiento.
    assert found(text="conexion bodegas") == [minutes.titulo]
    assert found(text="marcha") == found(kind="MANUAL") == [manual.titulo]
    assert found(text="marcha", kind="ACTA") == found(text="100%_") == []


def test_a_finished_project_is_only_read(ctx, private):
    project = load_project(private)
    document = write(ctx, project)
    for slug in ("start", "complete"):
        change_state(project, ACTIONS[slug], actor=who(ctx, "tec"), reason=None)

    db.session.commit()

    for forbidden in (
        lambda: create_document(project, words(), actor=who(ctx, "tec")),
        lambda: rewrite(ctx, document, contenido="Tarde"),
        lambda: set_document_archived(document, True, actor=who(ctx, "tec")),
    ):
        with pytest.raises(ProjectRuleError):
            forbidden()

        db.session.rollback()


def test_a_project_with_a_document_is_never_deleted(ctx, private):
    project = load_project(private)
    write(ctx, project)

    with pytest.raises(ProjectRuleError):
        delete_project(project, actor=who(ctx, "admin"))

    db.session.rollback()


def test_nobody_rewrites_a_saved_version(ctx, private):
    document = write(ctx, load_project(private))
    get_version(document, 1).contenido = "Otra cosa"

    with pytest.raises(DocumentVersionImmutableError):
        db.session.flush()

    db.session.rollback()
    db.session.delete(get_version(document, 1))

    with pytest.raises(DocumentVersionImmutableError):
        db.session.flush()

    db.session.rollback()


@pytest.mark.parametrize(
    ("change", "constraint"),
    [
        ({"tipo": "RECETA"}, "tipo"),
        ({"titulo": " "}, "titulo_no_vacio"),
        ({"contenido": "\n"}, "contenido"),
        ({"contenido": "x" * (MAX_DOCUMENT_CONTENT_LENGTH + 1)}, "contenido"),
        ({"numero": 0}, "numero"),
    ],
)
def test_the_database_keeps_them_coherent(ctx, private, change, constraint):
    values = words() | {"numero": 1} | change
    db.session.add(
        DocumentoProyecto(
            proyecto_id=load_project(private).id, usuario_creacion_id=ctx["tec"]["id"], **values
        )
    )

    with pytest.raises(IntegrityError, match=f"ck_documentos_proyecto_{constraint}"):
        db.session.flush()

    db.session.rollback()


# --- Quién puede ------------------------------------------------------------------------------


def test_who_writes_and_who_archives(ctx):
    """Escribe quien participa o gestiona; archiva quien gestiona o quien lo escribió."""
    project = team_project(ctx, members=("tec", "tec2"))
    document = write(ctx, project, "tec")

    def allowed(policy, thing):
        return {key for key in ("req", "tec", "tec2", "sup", "admin") if policy(who(ctx, key), thing)}

    assert allowed(can_contribute, project) == {"tec", "tec2", "sup", "admin"}
    assert allowed(can_archive_document, document) == {"tec", "sup", "admin"}


@pytest.mark.parametrize(
    ("key", "read", "change", "archive"),
    [
        ("tec", 200, 200, 200),
        ("tec2", 200, 200, 403),
        ("admin", 200, 200, 200),
        ("sup", 404, 404, 404),
        ("req", 403, 403, 403),
    ],
)
def test_the_routes_ask_for_it(client, app, team, private, key, read, change, archive):
    with app.app_context():
        document = write(team, load_project(private))
        rewrite(team, document, contenido="Segunda")

    login(client, team[key])
    url = f"/projects/{private}/documents"

    for path, expected in {
        "": read,
        "/1": read,
        "/1/versions/1": read,
        "/1/download": read,
        "/new": change,
        "/1/edit": change,
        "/1/versions/1/recover": change,
        "/1/archive": archive,
        "/1/restore": archive,
    }.items():
        assert client.get(url + path).status_code == expected, path

    if read == 200:
        assert client.get(f"{url}/2").status_code == 404
        assert client.get(f"{url}/1/versions/3").status_code == 404
        page = text(client.get(f"{url}/1"))
        assert (f"{url}/1/archive" in page) == (archive == 200)


def test_who_supervises_reads_a_team_project_without_being_in_it(client, app, team):
    """Lo ve y lo gestiona por su grupo; quien no participa ni gestiona no lo ve."""
    with app.app_context():
        number = team_project(team, by="admin").public_id
        write(team, load_project(number), "admin")

    login(client, team["sup"])
    assert client.get(f"/projects/{number}/documents/1/edit").status_code == 200


# --- Las pantallas ----------------------------------------------------------------------------


def test_writing_correcting_and_going_back(client, team, private):
    login(client, team["tec2"])
    url = f"/projects/{private}/documents"
    assert "Todavía no hay documentos" in text(client.get(url))
    assert OUTLINES["ACTA"].split("\n")[0] in text(client.get(f"{url}/new?tipo=ACTA"))
    assert "## " not in text(client.get(f"{url}/new?tipo=NADA")).split("<textarea")[1].split("</textarea>")[0]

    empty = client.post(f"{url}/new", data=words(titulo="", contenido="Lo que escribí"))
    assert "Escribe el título." in text(empty) and "Lo que escribí" in text(empty)

    done = client.post(
        f"{url}/new",
        data=words(contenido="## <i>Uno</i>\n- **a**\n## Dos\n3. c"),
        follow_redirects=True,
    )
    page = text(done)
    assert "fue creado" in page and "En esta página" in page
    assert 'id="apartado-2"' in page and '<ol class="rich-text__list" start="3">' in page
    assert "&lt;i&gt;Uno&lt;/i&gt;" in page and "<li><strong>a</strong></li>" in page

    client.post(f"{url}/1/edit", data=words(contenido="Ahora esto", version=1))
    old = text(client.get(f"{url}/1/versions/1"))
    assert "Estás viendo la versión 1" in old and "Ahora esto" not in old
    assert client.post(f"{url}/1/versions/1/recover").status_code == 302
    assert "<li><strong>a</strong></li>" in text(client.get(f"{url}/1"))
    assert "Versión 3 (la actual)" in plain_text(client.get(f"{url}/1"))
    assert "escribió un documento" in plain_text(client.get(f"/projects/{private}/history"))


def test_a_late_save_keeps_what_was_written_and_can_insist(client, app, team, private):
    with app.app_context():
        document = write(team, load_project(private))
        rewrite(team, document, contenido="De Diego")

    login(client, team["tec2"])
    url = f"/projects/{private}/documents/1"
    late = text(client.post(f"{url}/edit", data=words(contenido="De Valentina", version=1)))
    assert "guardó otra versión mientras escribías" in late and "De Valentina</textarea>" in late
    assert '<input type="hidden" name="version" value="2">' in late

    assert client.post(f"{url}/edit", data=words(contenido="De Valentina", version=2)).status_code == 302

    with app.app_context():
        assert db.session.scalar(db.select(db.func.count()).select_from(DocumentoVersion)) == 3


def test_the_download_is_what_was_written(client, app, team, private):
    with app.app_context():
        write(team, load_project(private), titulo="Acta nº 1: \"partida\"/ñandú", contenido="**Uno**")

    login(client, team["tec"])
    response = client.get(f"/projects/{private}/documents/1/download")

    assert response.get_data(as_text=True).endswith("ñandú\n\n**Uno**\n")
    assert response.mimetype == "text/markdown"
    assert response.headers["Content-Disposition"] == (
        f'attachment; filename="P-{private}-Acta-no-1-partida-nandu.md"'
    )


def test_the_list_always_costs_the_same(client, app, team, private):
    login(client, team["tec"])
    url = f"/projects/{private}/documents"

    def count() -> int:
        with app.app_context(), QueryCounter() as counter:
            assert client.get(url).status_code == 200

        return counter.count

    with app.app_context():
        write(team, load_project(private))

    count()
    before = count()

    with app.app_context():
        for number in range(6):
            document = write(team, load_project(private), titulo=f"Acta {number}")
            rewrite(team, document, "tec2", contenido="Otra")

    assert count() == before


def test_the_files_stay_where_they_were(client, team, private):
    login(client, team["tec"])
    page = text(client.get(f"/projects/{private}/files"))

    assert f'href="/projects/{private}/documents"' in page
