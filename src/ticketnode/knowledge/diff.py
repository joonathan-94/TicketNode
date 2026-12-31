"""Qué cambió entre dos versiones de un artículo, línea a línea."""

from difflib import SequenceMatcher

from ..models import ArticleVisibility

SAME, ADDED, REMOVED = "same", "added", "removed"
_VISIBILITY = {ArticleVisibility.PRIVADO.value: "Privado", ArticleVisibility.PUBLICO.value: "Público"}


def _lines(text) -> list[str]:
    """El título y la visibilidad van como líneas: así un cambio en ellos se ve igual."""
    return [
        f"Título: {text.titulo}",
        f"Visibilidad: {_VISIBILITY[text.visibilidad]}",
        "",
        *text.contenido.split("\n"),
    ]


def compare(before, after) -> list[tuple[str, str]]:
    """Las líneas de pasar de `before` a `after` (artículos o versiones), cada una marcada como
    igual, agregada o quitada."""
    old, new = _lines(before), _lines(after)
    changes: list[tuple[str, str]] = []

    for tag, i1, i2, j1, j2 in SequenceMatcher(a=old, b=new, autojunk=False).get_opcodes():
        if tag == "equal":
            changes += [(SAME, line) for line in old[i1:i2]]
        else:
            changes += [(REMOVED, line) for line in old[i1:i2]]
            changes += [(ADDED, line) for line in new[j1:j2]]

    return changes
