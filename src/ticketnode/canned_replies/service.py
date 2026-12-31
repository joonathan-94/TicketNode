"""Las respuestas predefinidas: gestión y sustitución de sus marcadores.

Ninguna función hace commit: lo hace la ruta. Cada cambio queda en la auditoría como el de
un catálogo (`entidad_tipo` "respuesta_predefinida").
"""

from datetime import UTC, datetime

from sqlalchemy.exc import IntegrityError

from ..audit.service import AuditAction, record_admin_event
from ..cleaning import blank_to_none
from ..extensions import db
from ..models import RespuestaPredefinida, User

ENTITY = "respuesta_predefinida"


class DuplicateTitleError(ValueError):
    """Ya hay una respuesta con ese título."""


def list_replies(status: str = "") -> list[RespuestaPredefinida]:
    query = db.select(RespuestaPredefinida).order_by(db.func.lower(RespuestaPredefinida.titulo))

    if status:
        query = query.where(RespuestaPredefinida.activo.is_(status == "activo"))

    return list(db.session.scalars(query))


def filled_replies(ticket) -> list[dict]:
    """Las respuestas activas con sus marcadores ya puestos para este ticket."""
    return [
        {"id": reply.id, "title": reply.titulo, "text": fill(reply.texto, ticket)}
        for reply in list_replies("activo")
    ]


def fill(text: str, ticket) -> str:
    """Sustituye `{ticket}` y `{solicitante}`.

    Sin solicitantes, `{solicitante}` se deja a la vista: quien escribe lo nota y lo
    completa antes de publicar.
    """
    text = text.replace("{ticket}", f"#{ticket.public_id}")
    names = [link.solicitante.nombre for link in ticket.solicitantes_vigentes]

    if not names:
        return text

    joined = names[0] if len(names) == 1 else f"{', '.join(names[:-1])} y {names[-1]}"

    return text.replace("{solicitante}", joined)


def create_reply(*, actor: User, titulo: str, texto: str) -> RespuestaPredefinida:
    reply = RespuestaPredefinida(titulo=titulo, texto=texto, usuario_creacion_id=actor.id)
    db.session.add(reply)
    _flush()
    _audit(AuditAction.CATALOGO_CREADO, reply, actor, new_value={"titulo": titulo, "texto": texto})

    return reply


def update_reply(reply: RespuestaPredefinida, *, actor: User, titulo: str, texto: str) -> bool:
    """Devuelve si hubo algo que cambiar."""
    before = {"titulo": reply.titulo, "texto": reply.texto}
    after = {"titulo": titulo, "texto": texto}
    changed = [field for field in after if before[field] != after[field]]

    if not changed:
        return False

    reply.titulo, reply.texto = titulo, texto
    _touch(reply, actor)
    _flush()
    _audit(
        AuditAction.CATALOGO_MODIFICADO,
        reply,
        actor,
        old_value={field: before[field] for field in changed},
        new_value={field: after[field] for field in changed},
    )

    return True


def set_reply_active(reply: RespuestaPredefinida, active: bool, *, actor: User, reason: str | None) -> None:
    reply.activo = active
    _touch(reply, actor)
    _audit(
        AuditAction.CATALOGO_ACTIVADO if active else AuditAction.CATALOGO_DESACTIVADO,
        reply,
        actor,
        old_value={"activo": not active},
        new_value={"activo": active},
        reason=blank_to_none(reason),
    )


def _touch(reply: RespuestaPredefinida, actor: User) -> None:
    reply.fecha_modificacion = datetime.now(UTC)
    reply.usuario_modificacion_id = actor.id


def _flush() -> None:
    # La unicidad la decide la base: dos personas a la vez no la pueden saltar.
    try:
        db.session.flush()
    except IntegrityError as error:
        db.session.rollback()
        raise DuplicateTitleError from error


def _audit(action, reply, actor, **kwargs) -> None:
    record_admin_event(
        action, actor=actor, entity_type=ENTITY, entity_id=reply.id, detail=reply.titulo, **kwargs
    )
