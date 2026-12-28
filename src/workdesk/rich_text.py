"""Texto con un formato mínimo: títulos («## »), listas («- »), pasos («1. ») y negrita («**»).

Lo usan los documentos de un proyecto y las notas de una versión. No se admite HTML: el texto se
guarda tal cual y aquí solo se separa en partes. Las plantillas las dibujan con sus propias etiquetas
y escapan cada línea, así que lo que alguien escriba nunca llega como código al navegador.
"""

import re
from typing import NamedTuple

from markupsafe import Markup, escape

TITLE, LIST, STEPS, TEXT = "titulo", "lista", "pasos", "texto"

_TITLE = re.compile(r"#+\s+(?=\S)")
_ITEM = re.compile(r"[-*]\s+(?=\S)")
# Hasta 999: «2026. Un año largo» es una frase, no un paso.
_STEP = re.compile(r"(\d{1,3})[.)]\s+(?=\S)")
_BOLD = "**"


class Block(NamedTuple):
    kind: str
    lines: list[str]
    # Con qué número empieza una lista de pasos.
    start: int = 1


def text_blocks(text: str) -> list[Block]:
    """El texto en partes. Las líneas seguidas del mismo tipo van juntas y una vacía las separa,
    salvo entre dos pasos: así la numeración no vuelve a empezar."""
    blocks: list[Block] = []
    open_kind = None

    for line in map(str.strip, text.split("\n")):
        if not line:
            open_kind = STEPS if open_kind == STEPS else None
            continue

        kind, content, start = _read(line)

        if kind == open_kind and kind != TITLE:
            blocks[-1].lines.append(content)
        else:
            blocks.append(Block(kind, [content], start))

        open_kind = kind

    return blocks


def _read(line: str) -> tuple[str, str, int]:
    if found := _TITLE.match(line):
        return TITLE, line[found.end() :], 1

    if found := _ITEM.match(line):
        return LIST, line[found.end() :], 1

    if found := _STEP.match(line):
        return STEPS, line[found.end() :], int(found[1])

    return TEXT, line, 1


def with_bold(line: str) -> Markup:
    """La línea escapada, con lo que va entre «**» en negrita. Un «**» sin pareja se deja como está."""
    parts = line.split(_BOLD)
    last = len(parts) - 1
    shown = Markup("")

    for position, part in enumerate(parts):
        if position % 2 == 0:
            shown += escape(part)
        elif position == last or not part.strip():
            shown += _BOLD + escape(part) + ("" if position == last else _BOLD)
        else:
            shown += Markup("<strong>{}</strong>").format(part)

    return shown
