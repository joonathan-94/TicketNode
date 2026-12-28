"""Los documentos de un proyecto: actas, especificaciones y manuales (EVO-56; docs/06, RN-243 a RN-245).

Cada vez que se guarda uno queda una versión completa, así que nunca se pierde lo que decía. Quién
puede hacer cada cosa lo comprueban las rutas. Nada hace commit.
"""

from sqlalchemy import func
from sqlalchemy.orm import defer, joinedload

from ..cleaning import normalize_newlines, single_line
from ..extensions import db
from ..models import DocumentoProyecto, DocumentoVersion, ProjectEvent, Proyecto, User
from ..models.documento_proyecto import (
    DOCUMENT_TYPE_LABELS,
    MAX_DOCUMENT_CONTENT_LENGTH,
    MAX_DOCUMENT_TITLE_LENGTH,
    DocumentType,
)
from ..search import search_vector, text_search_query
from .base import ProjectDataError, ProjectRuleError, full_name, lock_editable
from .history import record_event

E = ProjectEvent

FIELDS = ("tipo", "titulo", "contenido")
PAGE_SIZE = 25

# Con qué texto se puede empezar, para no partir de una hoja en blanco.
OUTLINES = {
    DocumentType.ACTA: (
        "## Quiénes estuvieron\n- \n\n## Qué se habló\n- \n\n## Acuerdos\n1. \n\n## Próxima reunión\n"
    ),
    DocumentType.ESPECIFICACION: (
        "## Qué se necesita\n\n## Cómo debe funcionar\n- \n\n## Qué queda fuera\n- \n\n"
        "## Cómo sabremos que está listo\n- "
    ),
    DocumentType.MANUAL: (
        "## Antes de empezar\n- \n\n## Pasos\n1. \n\n## Cómo comprobar que funciona\n- \n\n"
        "## Si algo sale mal\n- "
    ),
}


# --- Leer ------------------------------------------------------------------------------------


def list_documents(
    project: Proyecto, page: int, *, kind: str | None = None, text: str = "", archived: bool = False
):
    """Los más recientes primero, sin traer su contenido."""
    changed = func.coalesce(DocumentoProyecto.fecha_modificacion, DocumentoProyecto.fecha_creacion)
    statement = (
        db.select(DocumentoProyecto)
        .where(
            DocumentoProyecto.proyecto_id == project.id,
            DocumentoProyecto.activo.is_(not archived),
        )
        .options(
            defer(DocumentoProyecto.contenido),
            joinedload(DocumentoProyecto.creado_por),
            joinedload(DocumentoProyecto.modificado_por),
        )
        .order_by(changed.desc(), DocumentoProyecto.id.desc())
    )

    if kind:
        statement = statement.where(DocumentoProyecto.tipo == kind)

    if text:
        # Son pocos por proyecto: se busca sin una columna guardada para eso.
        words = search_vector(
            func.concat_ws(" ", DocumentoProyecto.titulo, DocumentoProyecto.contenido)
        )
        statement = statement.where(words.op("@@")(text_search_query(text)))

    return db.paginate(
        statement, page=page, per_page=PAGE_SIZE, max_per_page=PAGE_SIZE, error_out=False
    )


def document_counts(project: Proyecto) -> dict[bool, int]:
    """Cuántos hay en uno y otro estado: `{True: en uso, False: archivados}`."""
    found = dict(
        db.session.execute(
            db.select(DocumentoProyecto.activo, func.count())
            .where(DocumentoProyecto.proyecto_id == project.id)
            .group_by(DocumentoProyecto.activo)
        ).all()
    )

    return {True: 0, False: 0} | found


def get_document(project: Proyecto, number: int) -> DocumentoProyecto | None:
    return db.session.scalar(
        db.select(DocumentoProyecto).where(
            DocumentoProyecto.proyecto_id == project.id, DocumentoProyecto.numero == number
        )
    )


def document_versions(document: DocumentoProyecto) -> list[DocumentoVersion]:
    """Todas, la última primero y sin su contenido."""
    return list(
        db.session.scalars(
            db.select(DocumentoVersion)
            .where(DocumentoVersion.documento_id == document.id)
            .options(defer(DocumentoVersion.contenido), joinedload(DocumentoVersion.usuario))
            .order_by(DocumentoVersion.numero.desc())
        )
    )


def get_version(document: DocumentoProyecto, number: int) -> DocumentoVersion | None:
    return db.session.get(DocumentoVersion, (document.id, number))


# --- Escribir --------------------------------------------------------------------------------


def create_document(project: Proyecto, raw: dict, *, actor: User) -> DocumentoProyecto:
    values = _clean(raw)
    lock_editable(project)
    last = db.session.scalar(
        db.select(func.max(DocumentoProyecto.numero)).where(
            DocumentoProyecto.proyecto_id == project.id
        )
    )
    document = DocumentoProyecto(
        **values,
        proyecto_id=project.id,
        numero=(last or 0) + 1,
        version=1,
        usuario_creacion_id=actor.id,
    )
    db.session.add(document)
    db.session.flush()
    _keep_version(document, actor)
    _record(E.DOCUMENTO_CREADO, document, actor)

    return document


def update_document(
    document: DocumentoProyecto, raw: dict, *, actor: User, expected_version: int | None
) -> bool:
    """Guarda otra versión. `False`, sin guardar nada, si no cambió. Si alguien guardó mientras
    tanto, lo dice sin perder lo escrito: al insistir queda como una versión más."""
    lock_editable(document.proyecto, document)
    _require_active(document)

    if expected_version != document.version:
        raise ProjectDataError(
            {
                "contenido": (
                    f"{_last_author(document)} guardó otra versión mientras escribías. Mira qué "
                    "cambió antes de guardar: si guardas ahora queda tu texto, y el suyo en las "
                    "versiones anteriores."
                )
            }
        )

    return _save(document, _clean(raw), actor)


def recover_version(document: DocumentoProyecto, number: int, *, actor: User) -> bool:
    """Vuelve a lo que decía una versión anterior, como una versión nueva."""
    lock_editable(document.proyecto, document)
    _require_active(document)
    old = get_version(document, number)

    if old is None:
        raise ProjectRuleError("Esa versión no existe.")

    return _save(
        document,
        {field: getattr(old, field) for field in FIELDS},
        actor,
        context={"recuperada": str(number)},
    )


def set_document_archived(document: DocumentoProyecto, archived: bool, *, actor: User) -> None:
    lock_editable(document.proyecto, document)

    if document.activo is not archived:
        raise ProjectRuleError(
            "El documento ya estaba archivado." if archived else "El documento ya estaba en uso."
        )

    document.activo = not archived
    _record(E.DOCUMENTO_ARCHIVADO if archived else E.DOCUMENTO_RESTAURADO, document, actor)
    db.session.flush()


# --- Piezas comunes --------------------------------------------------------------------------


def _save(document: DocumentoProyecto, values: dict, actor: User, *, context=None) -> bool:
    changed = {field: value for field, value in values.items() if getattr(document, field) != value}

    if not changed:
        return False

    # El título dice de cuál se trata, también cuando es lo que cambia.
    old = {"documento": document.titulo}

    if "tipo" in changed:
        old["tipo"] = document.tipo_nombre

    for field, value in changed.items():
        setattr(document, field, value)

    document.version += 1
    document.mark_modified(actor)
    db.session.flush()
    _keep_version(document, actor)
    new = {"documento": document.titulo} | (context or {})

    if "tipo" in changed:
        new["tipo"] = document.tipo_nombre

    record_event(
        E.DOCUMENTO_MODIFICADO, project=document.proyecto, actor=actor, old=old, new=new
    )

    return True


def _keep_version(document: DocumentoProyecto, actor: User) -> None:
    db.session.add(
        DocumentoVersion(
            documento_id=document.id,
            numero=document.version,
            usuario_id=actor.id,
            **{field: getattr(document, field) for field in FIELDS},
        )
    )
    db.session.flush()


def _clean(raw: dict) -> dict:
    problems: dict[str, str] = {}
    kind = raw.get("tipo")
    title = single_line(raw.get("titulo"))
    content = normalize_newlines(raw.get("contenido") or "").strip()

    if kind not in DOCUMENT_TYPE_LABELS:
        problems["tipo"] = "Elige qué es."

    if title is None:
        problems["titulo"] = "Escribe el título."
    elif len(title) > MAX_DOCUMENT_TITLE_LENGTH:
        problems["titulo"] = f"Máximo {MAX_DOCUMENT_TITLE_LENGTH} caracteres."

    if not content:
        problems["contenido"] = "Escribe el contenido."
    elif len(content) > MAX_DOCUMENT_CONTENT_LENGTH:
        problems["contenido"] = f"Máximo {MAX_DOCUMENT_CONTENT_LENGTH} caracteres."

    if problems:
        raise ProjectDataError(problems)

    return {"tipo": DocumentType(kind).value, "titulo": title, "contenido": content}


def _require_active(document: DocumentoProyecto) -> None:
    if not document.activo:
        raise ProjectRuleError("El documento está archivado: vuelve a usarlo para cambiarlo.")


def _last_author(document: DocumentoProyecto) -> str:
    return full_name(document.modificado_por or document.creado_por)


def _record(event: ProjectEvent, document: DocumentoProyecto, actor: User) -> None:
    record_event(
        event, project=document.proyecto, actor=actor, new={"documento": document.titulo}
    )
