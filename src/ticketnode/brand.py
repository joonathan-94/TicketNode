"""La marca dentro de la página, para poder animar sus partes (docs/11, sección 33).

Un `<img>` no deja mover lo que dibuja. Aquí se lee el SVG oficial y se escribe tal cual en la
plantilla: sigue habiendo un solo archivo por variante, y sus colores no se copian en ninguna parte.
"""

import re
from functools import lru_cache
from pathlib import Path

from markupsafe import Markup

_BRAND = Path(__file__).parent / "static" / "img" / "brand"


@lru_cache
def brand_svg(name: str, css_class: str) -> Markup:
    """El archivo `name` como elemento de la página, con las clases `css_class`."""
    drawing = (_BRAND / name).read_text(encoding="utf-8")
    prefix = Path(name).stem
    # El título saldría como globo al pasar el ratón: el nombre ya lo da `aria-label`.
    drawing = re.sub(r"\s*<title>.*?</title>", "", drawing)
    # Cada dibujo con sus propios `id`: repetidos, uno oculto dejaría sin degradados al otro.
    drawing = re.sub(r'id="([\w-]+)"', rf'id="{prefix}-\1"', drawing)
    drawing = re.sub(r"url\(#([\w-]+)\)", rf"url(#{prefix}-\1)", drawing)
    drawing = re.sub(
        r' width="\d+" height="\d+"',
        f' class="{css_class}" data-brand="{name}"',
        drawing,
        count=1,
    )

    return Markup(drawing)
