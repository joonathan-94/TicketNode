"""Respuestas predefinidas de la demostración. Las carga `seed-demo-tickets`."""

from ..canned_replies.service import create_reply
from ..extensions import db
from ..models import RespuestaPredefinida, Role, User
from ..security import RoleCode

DEMO_REPLIES = (
    (
        "Recibimos tu solicitud",
        (
            "Hola {solicitante}. Recibimos tu ticket {ticket} y ya lo estamos revisando. "
            "Te avisaremos por aquí en cuanto tengamos novedades."
        ),
    ),
    (
        "Necesitamos más detalles",
        (
            "Hola {solicitante}. Para avanzar necesitamos saber desde cuándo ocurre, en qué equipo "
            "y qué mensaje aparece. Si puedes, adjunta una captura."
        ),
    ),
    (
        "Reiniciar y probar",
        (
            "Hola {solicitante}. Guarda tu trabajo, reinicia el equipo y vuelve a intentarlo. "
            "Cuéntanos si el problema sigue."
        ),
    ),
    (
        "Solución aplicada",
        (
            "Hola {solicitante}. Aplicamos la solución al ticket {ticket}. Pruébalo y confírmanos "
            "si quedó resuelto."
        ),
    ),
)


def seed_demo_replies() -> int:
    """Crea las que falten, por título, a nombre de un Supervisor, y devuelve cuántas creó.

    Hace commit. Sin ningún Supervisor (seed-demo) no crea ninguna.
    """
    actor = db.session.scalar(
        db.select(User)
        .join(Role)
        .where(Role.codigo == RoleCode.SUPERVISOR, User.activo)
        .order_by(User.username)
        .limit(1)
    )

    if actor is None:
        return 0

    existing = {
        title.lower() for title in db.session.scalars(db.select(RespuestaPredefinida.titulo))
    }
    missing = [(title, text) for title, text in DEMO_REPLIES if title.lower() not in existing]

    for title, text in missing:
        create_reply(actor=actor, titulo=title, texto=text)

    db.session.commit()

    return len(missing)
