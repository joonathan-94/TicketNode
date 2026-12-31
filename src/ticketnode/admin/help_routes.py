"""Los textos de la ayuda de cada pantalla (EVO-06), solo del Administrador. Las reglas están en
`knowledge/help_service.py`."""

from flask import abort, flash, redirect, render_template, request, url_for
from flask_wtf import FlaskForm
from wtforms import StringField, TextAreaField

from ..cleaning import (
    INTEGER_MAX,
    MAX_REASON_LENGTH,
    normalize_newlines,
    parse_int,
    strip_text,
)
from ..extensions import db
from ..help import AUDIENCES, TOPICS, help_articles, topic_items
from ..knowledge.help_service import (
    MAX_TIP_TEXT_LENGTH,
    MAX_TIP_TITLE_LENGTH,
    add_tip,
    audience_choices,
    get_item,
    get_topic,
    reset_tip,
    save_tip,
    show_tip,
)
from ..knowledge.service import (
    ArticleConflictError,
    ArticleRuleError,
    article_versions,
    get_version,
)
from ..models import HelpAudience
from ..security import admin_only, current_actor
from . import bp

_ROLE_LABELS = {roles: label for label, roles in AUDIENCES.values()}


class HelpTipForm(FlaskForm):
    """Un consejo. Los límites y la audiencia los comprueba el servicio."""

    titulo = StringField("Título", filters=[strip_text])
    texto = TextAreaField("Texto", filters=[normalize_newlines])
    audiencia = StringField("Quién lo ve", default=HelpAudience.TODOS.value)
    motivo = StringField("Motivo del cambio", filters=[strip_text])


@bp.get("/help")
@admin_only
def help_texts():
    articles = help_articles()

    return render_template(
        "admin/help_texts.html",
        topics=[(topic, topic_items(topic, articles[topic.key])) for topic in TOPICS],
        open_key=request.args.get("tema"),
        role_labels=_ROLE_LABELS,
    )


@bp.route("/help/<topic>/new", methods=["GET", "POST"])
@admin_only
def new_help_tip(topic: str):
    return _editor(_topic_or_404(topic))


@bp.route("/help/<topic>/<item>/edit", methods=["GET", "POST"])
@admin_only
def edit_help_tip(topic: str, item: str):
    found = _topic_or_404(topic)

    return _editor(found, _item_or_404(found, item))


@bp.get("/help/<topic>/<item>/versions")
@admin_only
def help_tip_versions(topic: str, item: str):
    found = _topic_or_404(topic)
    tip = _item_or_404(found, item)

    if tip.article is None:
        abort(404)

    return render_template(
        "admin/help_versions.html",
        topic=found,
        item=tip,
        versions=article_versions(tip.article),
    )


@bp.post("/help/<topic>/<item>/versions/<int:number>/restore")
@admin_only
def restore_help_tip(topic: str, item: str, number: int):
    found = _topic_or_404(topic)
    tip = _item_or_404(found, item)
    version = (
        get_version(tip.article, number) if tip.article and 0 < number <= INTEGER_MAX else None
    )

    if version is None:
        abort(404)

    return _run(
        found,
        lambda: save_tip(
            found,
            tip,
            actor=current_actor(),
            expected_version=_seen_version(),
            title=version.titulo,
            text=version.contenido,
            reason=f"Restaurada la versión {number}.",
        ),
        "El consejo vuelve a decir lo de esa versión.",
    )


@bp.post("/help/<topic>/<item>/<action>")
@admin_only
def change_help_tip(topic: str, item: str, action: str):
    if action not in ("hide", "show", "reset"):
        abort(404)

    found = _topic_or_404(topic)
    tip = _item_or_404(found, item)
    who = {"actor": current_actor(), "expected_version": _seen_version()}

    if action == "reset":
        return _run(found, lambda: reset_tip(tip, **who), "El consejo volvió a su texto original.")

    shown = action == "show"

    return _run(
        found,
        lambda: show_tip(found, tip, shown, **who),
        "El consejo se muestra otra vez." if shown else "El consejo dejó de mostrarse.",
    )


def _topic_or_404(key: str):
    return get_topic(key) or abort(404)


def _item_or_404(topic, ref: str):
    return get_item(topic, ref) or abort(404)


def _seen_version() -> int | None:
    return parse_int(request.form.get("version"), minimum=0, maximum=INTEGER_MAX)


def _back(topic):
    return redirect(url_for("admin.help_texts", tema=topic.key, _anchor=f"tema-{topic.key}"))


def _run(topic, operation, done: str):
    try:
        changed = operation()
    except ArticleRuleError as error:
        db.session.rollback()
        flash(str(error), "warning")
    else:
        db.session.commit()
        flash(done if changed else "El consejo ya estaba así.", "success" if changed else "info")

    return _back(topic)


def _editor(topic, item=None):
    form = HelpTipForm()
    error = None
    version = item.version if item else 0

    if form.validate_on_submit():
        data = {
            "actor": current_actor(),
            "title": form.titulo.data,
            "text": form.texto.data,
            "audience": form.audiencia.data,
        }
        version = _seen_version()

        try:
            if item is None:
                add_tip(topic, **data)
                changed = True
            else:
                changed = save_tip(
                    topic, item, expected_version=version, reason=form.motivo.data, **data
                )
        except ArticleConflictError:
            db.session.rollback()
            error = (
                "Otra persona cambió este consejo mientras lo editabas y no se guardó nada. Copia "
                "tu texto y vuelve a abrirlo."
            )
        except ArticleRuleError as problem:
            db.session.rollback()
            error = str(problem)
        else:
            db.session.commit()
            flash(
                "El consejo se guardó." if changed else "No había cambios que guardar.",
                "success" if changed else "info",
            )

            return _back(topic)
    elif item is not None and request.method == "GET":
        form.titulo.data, form.texto.data = item.tip.title, item.tip.text

        if item.factory is None:
            form.audiencia.data = item.article.ayuda_audiencia

    return render_template(
        "admin/help_form.html",
        form=form,
        topic=topic,
        item=item,
        version=version,
        error=error,
        audiences=audience_choices(topic),
        audience_label=_ROLE_LABELS.get(item.tip.roles) if item else None,
        title_max=MAX_TIP_TITLE_LENGTH,
        text_max=MAX_TIP_TEXT_LENGTH,
        reason_max=MAX_REASON_LENGTH,
    )
