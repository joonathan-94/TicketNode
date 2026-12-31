"""Los textos de la ayuda que cambia el Administrador (EVO-06; docs/06, RN-282 a RN-284).

Lo de fábrica vive en `help.py`. Aquí se guarda solo lo que se aparta de ello, como artículos de
tipo `AYUDA`, y con sus versiones:

- **publicado:** su texto rige en lugar del de fábrica;
- **sin publicar:** rige el de fábrica (se restauró, o solo se ocultó);
- **inactivo:** el consejo no se muestra.

Nada hace commit, como en `service.py`.
"""

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError

from ..audit import AuditAction, record_admin_event
from ..cleaning import clean_optional_reason, normalize_newlines
from ..extensions import db
from ..help import AUDIENCES, TOPICS, HelpItem, Topic, help_articles, topic_items
from ..models import Article, ArticleType, ArticleVisibility, Categoria, HelpAudience
from ..models.categoria import FALLBACK_CATEGORY_CODE
from ..security import can_manage_help
from .service import ArticleConflictError, ArticleRuleError, apply_changes, keep_version

# Un consejo se lee de un vistazo en un panel angosto.
MAX_TIP_TITLE_LENGTH = 80
MAX_TIP_TEXT_LENGTH = 300


def get_topic(key: str) -> Topic | None:
    return next((topic for topic in TOPICS if topic.key == key), None)


def get_item(topic: Topic, ref: str) -> HelpItem | None:
    items = topic_items(topic, help_articles(topic.key)[topic.key])

    return next((item for item in items if item.ref == ref), None)


def audience_choices(topic: Topic) -> list[tuple[str, str]]:
    """A quién se le puede escribir en un tema: nunca a quien no puede abrir sus pantallas."""
    return [
        (code.value, label)
        for code, (label, roles) in AUDIENCES.items()
        if topic.roles is None or roles is None or set(roles) & set(topic.roles)
    ]


def add_tip(topic: Topic, *, actor, title: str, text: str, audience: str) -> Article:
    """Agrega un consejo al final de un tema."""
    _require(actor)
    title, text = _clean(title, text)
    article = _new_article(
        topic, actor, title, text, ayuda_audiencia=_clean_audience(topic, audience)
    )
    _publish_values(article)
    db.session.flush()
    keep_version(article, actor)
    _audit(AuditAction.ARTICULO_CREADO, article, actor, new={"tema": topic.title})

    return article


def save_tip(
    topic: Topic,
    item: HelpItem,
    *,
    actor,
    expected_version: int | None,
    title: str,
    text: str,
    audience: str | None = None,
    reason: str | None = None,
) -> bool:
    """Cambia un consejo. `False` si ya decía eso. Escribir lo de fábrica es restaurarlo."""
    _require(actor)
    title, text = _clean(title, text)
    reason = clean_optional_reason(reason, ArticleRuleError)
    changes = {"titulo": title, "contenido": text}

    if item.version != expected_version:
        raise ArticleConflictError()

    if item.factory is None and audience is not None:
        changes["ayuda_audiencia"] = _clean_audience(topic, audience)

    same_audience = (
        "ayuda_audiencia" not in changes
        or changes["ayuda_audiencia"] == item.article.ayuda_audiencia
    )

    if (title, text) == (item.tip.title, item.tip.text) and same_audience:
        return False

    if item.factory is not None and (title, text) == (item.factory.title, item.factory.text):
        return reset_tip(item, actor=actor, expected_version=expected_version)

    article = item.article or _replacement(topic, item, actor)
    said = (article.titulo, article.contenido)
    apply_changes(
        article,
        actor,
        article.version,
        changes | {"publicado": True, "fecha_publicacion": func.now()},
    )

    if said != (title, text):
        keep_version(article, actor, reason)

    _audit(
        AuditAction.ARTICULO_MODIFICADO,
        article,
        actor,
        new={"tema": topic.title, "contenido": "modificado"},
        reason=reason,
    )

    return True


def reset_tip(item: HelpItem, *, actor, expected_version: int | None) -> bool:
    """Vuelve al texto de fábrica, como una versión más. `False` si ya regía."""
    _require(actor)

    if item.version != expected_version:
        raise ArticleConflictError()

    if not item.changed:
        return False

    reason = "Restaurado el texto original."
    apply_changes(
        item.article,
        actor,
        item.version,
        {
            "titulo": item.factory.title,
            "contenido": item.factory.text,
            "publicado": False,
            "fecha_publicacion": None,
        },
    )
    keep_version(item.article, actor, reason)
    _audit(AuditAction.ARTICULO_MODIFICADO, item.article, actor, reason=reason)

    return True


def show_tip(
    topic: Topic, item: HelpItem, shown: bool, *, actor, expected_version: int | None
) -> bool:
    """Oculta un consejo o lo vuelve a mostrar. `False` si ya estaba así."""
    _require(actor)

    if item.version != expected_version:
        raise ArticleConflictError()

    if item.hidden != shown:
        return False

    article = item.article or _replacement(topic, item, actor)
    apply_changes(
        article,
        actor,
        article.version,
        {
            "activo": shown,
            "fecha_desactivacion": None if shown else func.now(),
            "usuario_desactivacion_id": None if shown else actor.id,
        },
    )
    _audit(
        AuditAction.ARTICULO_ACTIVADO if shown else AuditAction.ARTICULO_DESACTIVADO,
        article,
        actor,
    )

    return True


# --- Ayudantes -------------------------------------------------------------------------------


def _require(actor) -> None:
    if not can_manage_help(actor):
        raise PermissionError("Solo el Administrador cambia los textos de la ayuda.")


def _clean(title: str, text: str) -> tuple[str, str]:
    title = " ".join((title or "").split())
    text = " ".join((normalize_newlines(text) or "").split())

    if not title or not text:
        raise ArticleRuleError("Escribe el título y el texto.")

    if len(title) > MAX_TIP_TITLE_LENGTH or len(text) > MAX_TIP_TEXT_LENGTH:
        raise ArticleRuleError(
            f"El título admite {MAX_TIP_TITLE_LENGTH} caracteres y el texto, "
            f"{MAX_TIP_TEXT_LENGTH}."
        )

    return title, text


def _clean_audience(topic: Topic, audience: str) -> str:
    if audience not in {code for code, _label in audience_choices(topic)}:
        raise ArticleRuleError("Elige quién lo ve.")

    return HelpAudience(audience).value


def _new_article(topic: Topic, actor, title: str, text: str, **who) -> Article:
    # La categoría es obligatoria en un artículo y aquí no significa nada.
    category = db.session.scalar(
        db.select(Categoria.id).where(Categoria.codigo == FALLBACK_CATEGORY_CODE)
    )

    if category is None:
        raise ArticleRuleError("Faltan los catálogos iniciales: ejecuta «seed-catalogs».")

    article = Article(
        tipo=ArticleType.AYUDA.value,
        titulo=title,
        contenido=text,
        categoria_id=category,
        visibilidad=ArticleVisibility.PRIVADO.value,
        autor_usuario_id=actor.id,
        ayuda_tema=topic.key,
        **who,
    )
    db.session.add(article)

    return article


def _publish_values(article: Article) -> None:
    article.publicado = True
    article.fecha_publicacion = func.now()


def _replacement(topic: Topic, item: HelpItem, actor) -> Article:
    """El artículo de un consejo de fábrica que se toca por primera vez. Su versión 1 es el texto
    original; todavía no lo reemplaza."""
    try:
        # Si otra persona lo tocó a la vez, la restricción única lo rechaza.
        with db.session.begin_nested():
            article = _new_article(
                topic, actor, item.factory.title, item.factory.text, ayuda_clave=item.factory.key
            )
            db.session.flush()
    except IntegrityError as error:
        raise ArticleConflictError() from error

    keep_version(article, actor, "Texto original.")

    return article


def _audit(action, article: Article, actor, *, new=None, reason=None) -> None:
    record_admin_event(
        action,
        actor=actor,
        entity_type="ayuda",
        entity_id=article.id,
        detail=article.titulo,
        new_value=new,
        reason=reason,
    )
