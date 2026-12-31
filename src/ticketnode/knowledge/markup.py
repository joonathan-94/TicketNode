"""El poco formato de un artículo (RN-281) y las plantillas de guías y runbooks.

No es Markdown: solo «## » para un subtítulo y bloques entre líneas ``` para el código. Todo
lo demás es texto tal cual, y la plantilla HTML lo escapa como siempre.
"""

from ..models import ArticleType

FENCE = "```"
HEADING = "## "

_SECTIONS = ("Síntomas", "Precondiciones", "Pasos", "Verificación", "Reversión")
_TEMPLATE = "\n\n\n".join(f"{HEADING}{section}" for section in _SECTIONS)

TEMPLATES = {ArticleType.GUIA.value: _TEMPLATE, ArticleType.RUNBOOK.value: _TEMPLATE}


def blocks(content: str) -> list[tuple[str, str]]:
    """El contenido en trozos `heading`, `code` y `text`. Un bloque de código sin cerrar llega
    hasta el final; los trozos vacíos se descartan."""
    result: list[tuple[str, str]] = []
    lines: list[str] = []
    in_code = False

    def close(kind: str) -> None:
        text = "\n".join(lines).strip("\n")
        lines.clear()

        if text.strip():
            result.append((kind, text))

    for line in content.split("\n"):
        if line.strip().startswith(FENCE):
            close("code" if in_code else "text")
            in_code = not in_code
        elif not in_code and line.startswith(HEADING):
            close("text")
            result.append(("heading", line[len(HEADING) :].strip()))
        else:
            lines.append(line)

    close("code" if in_code else "text")

    return result


def plain_article(content: str) -> str:
    """El contenido sin las marcas, para los extractos de las tarjetas."""
    return " ".join(text for _kind, text in blocks(content or ""))
