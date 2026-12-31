"""Guías de descripción de las categorías de la demostración. Las carga `seed-demo-tickets`."""

from ..catalogs.service import update_category
from ..extensions import db
from ..models import Categoria, Role, User
from ..security import RoleCode

DEMO_GUIDES = {
    "Impresoras": "¿Qué impresora es y dónde está?\n\n¿Qué pasa al imprimir?\n\n¿Aparece algún mensaje?",
    "Redes": "¿Desde cuándo ocurre?\n\n¿Te pasa solo a ti o también a tus compañeros?\n\n¿Con cable o por wifi?",
    "Correo": "¿Qué no puedes hacer: enviar, recibir o entrar?\n\n¿Qué mensaje aparece, tal como se ve?",
    "Hardware": "¿Qué equipo es?\n\n¿Qué hace o deja de hacer?\n\n¿Se cayó, se mojó o hizo algún ruido?",
}


def seed_demo_guides() -> int:
    """Pone la guía a las categorías de la demostración que no tengan una. Hace commit.

    A nombre de un Administrador o un Supervisor; sin ninguno no cambia nada.
    """
    actor = db.session.scalar(
        db.select(User)
        .join(Role)
        .where(Role.codigo.in_((RoleCode.ADMINISTRADOR, RoleCode.SUPERVISOR)), User.activo)
        .order_by(Role.codigo, User.username)
        .limit(1)
    )

    if actor is None:
        return 0

    categories = db.session.scalars(
        db.select(Categoria).where(
            Categoria.nombre.in_(DEMO_GUIDES), Categoria.plantilla_descripcion.is_(None)
        )
    ).all()

    for category in categories:
        update_category(
            category,
            actor=actor,
            nombre=category.nombre,
            descripcion=category.descripcion,
            orden=category.orden,
            plantilla_descripcion=DEMO_GUIDES[category.nombre],
        )

    db.session.commit()

    return len(categories)
