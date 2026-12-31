"""Los documentos de un proyecto (EVO-56; docs/06, RN-243 a RN-245).

Los lee quien ve el proyecto y los escribe quien participa en él o lo gestiona.
"""

from flask import abort, flash, redirect, render_template, request, url_for
from flask_login import current_user

from ..extensions import db
from ..models.documento_proyecto import (
    DOCUMENT_TYPE_LABELS,
    MAX_DOCUMENT_CONTENT_LENGTH,
    MAX_DOCUMENT_TITLE_LENGTH,
    DocumentType,
)
from ..query_params import page_arg
from ..rich_text import text_blocks
from ..security import can_archive_document, can_contribute, current_actor
from . import bp
from .access import staff_only, visible_project
from .base import ProjectDataError, ProjectRuleError
from .documents import (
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
from .forms import DocumentForm
from .release_routes import text_download
from .routes import confirm_operation, page_context, stop_if_read_only, turn_back

MAX_QUERY_LENGTH = 100


@bp.get("/<int:public_id>/documents")
@staff_only
def documents_page(public_id: int):
    project = visible_project(public_id)
    text = request.args.get("q", "").strip()[:MAX_QUERY_LENGTH]
    kind = request.args.get("tipo")
    kind = kind if kind in DOCUMENT_TYPE_LABELS else None
    archived = request.args.get("vista") == "archivados"

    return render_template(
        "projects/documents/index.html",
        **page_context(project),
        pagination=list_documents(project, page_arg(), kind=kind, text=text, archived=archived),
        counts=document_counts(project),
        types=[(code.value, label) for code, label in DOCUMENT_TYPE_LABELS.items()],
        kind=kind,
        text=text,
        archived=archived,
    )


@bp.get("/<int:public_id>/documents/<int:number>")
@staff_only
def document_page(public_id: int, number: int):
    project = visible_project(public_id)
    document = _document_or_404(project, number)
    context = page_context(project)

    return render_template(
        "projects/documents/detail.html",
        **context,
        document=document,
        shown=document,
        blocks=text_blocks(document.contenido),
        versions=document_versions(document),
        can_edit=context["can_write"] and document.activo,
        can_archive=not project.solo_lectura and can_archive_document(current_user, document),
    )


@bp.get("/<int:public_id>/documents/<int:number>/versions/<int:version>")
@staff_only
def document_version_page(public_id: int, number: int, version: int):
    """Cómo decía una versión anterior."""
    project = visible_project(public_id)
    document = _document_or_404(project, number)
    shown = _version_or_404(document, version)
    context = page_context(project)

    return render_template(
        "projects/documents/detail.html",
        **context,
        document=document,
        shown=shown,
        blocks=text_blocks(shown.contenido),
        versions=document_versions(document),
        can_edit=context["can_write"] and document.activo,
        can_archive=False,
    )


@bp.route("/<int:public_id>/documents/new", methods=["GET", "POST"])
@staff_only
def document_new(public_id: int):
    project = _writable(public_id)
    back = url_for("projects.documents_page", public_id=public_id)

    if (stopped := stop_if_read_only(project, back)) is not None:
        return stopped

    form = DocumentForm()

    if request.method == "GET":
        kind = request.args.get("tipo")
        form.tipo.data = kind if kind in DOCUMENT_TYPE_LABELS else DocumentType.OTRO.value
        form.contenido.data = OUTLINES.get(form.tipo.data, "")

    if form.validate_on_submit():
        try:
            document = create_document(project, form.raw(), actor=current_actor())
            db.session.commit()
        except ProjectDataError as error:
            db.session.rollback()
            form.add_problems(error)
        except ProjectRuleError as error:
            return turn_back(back, error)
        else:
            flash(f"El documento «{document.titulo}» fue creado.", "success")

            return redirect(_url(project, document))

    return _form_page(project, form, back)


@bp.route("/<int:public_id>/documents/<int:number>/edit", methods=["GET", "POST"])
@staff_only
def document_edit(public_id: int, number: int):
    project = _writable(public_id)
    document = _document_or_404(project, number)
    back = _url(project, document)

    if (stopped := stop_if_read_only(project, back)) is not None:
        return stopped

    if not document.activo:
        flash("El documento está archivado: vuelve a usarlo para cambiarlo.", "error")

        return redirect(back)

    form = DocumentForm(obj=document)

    if form.validate_on_submit():
        try:
            changed = update_document(
                document, form.raw(), actor=current_actor(), expected_version=form.version.data
            )
            db.session.commit()
        except ProjectDataError as error:
            db.session.rollback()
            form.add_problems(error)
            # Ya sabe que hay otra versión: si insiste, la suya queda después.
            form.version.data = document.version
        except ProjectRuleError as error:
            return turn_back(back, error)
        else:
            flash(
                "El documento fue actualizado." if changed else "No había cambios que guardar.",
                "success",
            )

            return redirect(back)

    return _form_page(project, form, back, document)


def _form_page(project, form: DocumentForm, back: str, document=None):
    return render_template(
        "projects/documents/form.html",
        project=project,
        document=document,
        form=form,
        back=back,
        types=[(code.value, label) for code, label in DOCUMENT_TYPE_LABELS.items()],
        max_title=MAX_DOCUMENT_TITLE_LENGTH,
        max_content=MAX_DOCUMENT_CONTENT_LENGTH,
    )


@bp.route(
    "/<int:public_id>/documents/<int:number>/versions/<int:version>/recover",
    methods=["GET", "POST"],
)
@staff_only
def document_recover(public_id: int, number: int, version: int):
    project = _writable(public_id)
    document = _document_or_404(project, number)
    shown = _version_or_404(document, version)

    def operation(_form) -> str:
        changed = recover_version(document, version, actor=current_actor())

        return (
            f"El documento vuelve a decir lo de la versión {version}."
            if changed
            else "El documento ya decía eso: no había nada que recuperar."
        )

    return confirm_operation(
        project,
        operation,
        back=_url(project, document),
        heading=f"Recuperar la versión {version}",
        message=(
            f"«{shown.titulo}» vuelve a decir lo de la versión {version}. La actual no se pierde: "
            "queda en las versiones anteriores."
        ),
        button="Recuperar",
    )


@bp.route(
    "/<int:public_id>/documents/<int:number>/archive",
    methods=["GET", "POST"],
    defaults={"archived": True},
)
@bp.route(
    "/<int:public_id>/documents/<int:number>/restore",
    methods=["GET", "POST"],
    defaults={"archived": False},
)
@staff_only
def document_archive(public_id: int, number: int, archived: bool):
    """Archivar un documento o volver a usarlo."""
    project = visible_project(public_id)
    document = _document_or_404(project, number)

    if not can_archive_document(current_user, document):
        abort(403)

    def operation(_form) -> str:
        set_document_archived(document, archived, actor=current_actor())

        return "El documento quedó archivado." if archived else "El documento está en uso otra vez."

    return confirm_operation(
        project,
        operation,
        back=_url(project, document),
        heading="Archivar documento" if archived else "Volver a usar el documento",
        message=(
            f"«{document.titulo}» sale de la lista y no se puede cambiar. No se borra: está en "
            "«Archivados», con todas sus versiones."
            if archived
            else f"«{document.titulo}» vuelve a la lista y se puede cambiar."
        ),
        button="Archivar" if archived else "Volver a usar",
    )


@bp.get("/<int:public_id>/documents/<int:number>/download")
@staff_only
def document_download(public_id: int, number: int):
    """El texto tal como se escribió, para llevarlo a otra parte."""
    project = visible_project(public_id)
    document = _document_or_404(project, number)

    return text_download(
        f"# {document.titulo}\n\n{document.contenido}\n",
        project.codigo,
        document.titulo,
        document.numero,
    )


# --- Piezas comunes --------------------------------------------------------------------------


def _writable(public_id: int):
    project = visible_project(public_id)

    if not can_contribute(current_user, project):
        abort(403)

    return project


def _document_or_404(project, number: int):
    document = get_document(project, number)

    if document is None:
        abort(404)

    return document


def _version_or_404(document, number: int):
    version = get_version(document, number)

    if version is None:
        abort(404)

    return version


def _url(project, document) -> str:
    return url_for(
        "projects.document_page", public_id=project.public_id, number=document.numero
    )
