"""Los archivos de marca (`static/img/brand/`) son vectores ligeros y su geometría no cambia.

La marca de TicketNode es un ticket con talón y una N que termina en ✓ (docs/11, sección 3.3).
Cada SVG está dibujado con trazados, también el nombre: se ve nítido a cualquier tamaño, igual
en todos los equipos (no depende de una fuente instalada) y pesa unos pocos KB. Estas pruebas
impiden que vuelva a entrar una imagen incrustada o un texto que dependa de una fuente.
"""

import re
import struct
from pathlib import Path

import pytest

BRAND = Path(__file__).resolve().parents[1] / "src" / "ticketnode" / "static" / "img" / "brand"

VARIANTS = ("mark", "logo", "login-brand")
SVG_FILES = ["favicon.svg"] + [
    f"ticketnode-{variant}{suffix}.svg" for variant in VARIANTS for suffix in ("", "-inverse")
]

PNG_SIZES = {
    "favicon-32x32.png": 32,
    "apple-touch-icon.png": 180,
    "icon-192x192.png": 192,
    "icon-512x512.png": 512,
    "icon-maskable-512x512.png": 512,
}

# El mayor pesa hoy unos 6,5 KB.
MAX_BYTES = 12 * 1024


def _text(name: str) -> str:
    return (BRAND / name).read_text(encoding="utf-8")


def test_the_folder_holds_only_the_official_files():
    expected = {*SVG_FILES, *PNG_SIZES, "favicon.ico", "ticketnode-social-preview.png"}

    assert {path.name for path in BRAND.iterdir()} == expected


@pytest.mark.parametrize("name", SVG_FILES)
def test_a_brand_file_stays_under_its_size_cap(name):
    size = (BRAND / name).stat().st_size

    assert size <= MAX_BYTES, f"{name} pesa {size:,} bytes (tope {MAX_BYTES:,})"


@pytest.mark.parametrize("name", SVG_FILES)
def test_a_brand_file_is_drawn_with_paths_only(name):
    text = _text(name)

    assert "<title>TicketNode</title>" in text
    assert re.findall(r"<(?:image|text|style|script|foreignObject)\b", text) == []
    assert "data:" not in text


@pytest.mark.parametrize("variant", VARIANTS)
def test_the_inverse_variant_only_changes_the_colors(variant):
    """La principal y la inversa son el mismo dibujo: cambiar de tema no mueve nada."""
    colors = re.compile(r"#[0-9a-f]{6}")
    main, inverse = _text(f"ticketnode-{variant}.svg"), _text(f"ticketnode-{variant}-inverse.svg")

    assert main != inverse
    assert colors.sub("", main) == colors.sub("", inverse)


@pytest.mark.parametrize(("name", "size"), PNG_SIZES.items())
def test_an_icon_has_the_size_its_name_says(name, size):
    header = (BRAND / name).read_bytes()[16:24]

    assert struct.unpack(">II", header) == (size, size)


def test_the_sidebar_window_depends_on_the_geometry_of_the_inverse_logo():
    # `layout.css` recorta el logotipo inverso con las coordenadas de su interior (el isotipo
    # en x 0-96 de un lienzo de 336 x 64): cambiarlas desplazaría «TicketNode».
    logo, mark = _text("ticketnode-logo-inverse.svg"), _text("ticketnode-mark-inverse.svg")

    assert 'viewBox="0 0 336 64"' in logo
    assert 'viewBox="0 0 96 64"' in mark

    starts = [float(x) for x in re.findall(r'<path fill="#[0-9a-f]{6}" d="M([\d.]+)', logo)]

    assert len(starts) == 2 and min(starts) > 96, "las letras empiezan después del isotipo"
