"""Reglas del frontend que ninguna otra prueba vigila (docs/10, sección 30; docs/11, 41.1).

- **Colores solo con tokens `--wd-*`.** Se definen en `app.css`; ninguna otra hoja,
  plantilla ni script escribe un color a mano: ni `#hex`, ni `rgb()`, ni los tres números
  que pide Bootstrap (`29, 78, 216`), ni un nombre de color (`white`). Así el tema oscuro
  será dar otros valores a los mismos tokens. Todo token que se usa existe (una errata en
  `var(--wd-...)` no da ningún error: el navegador descarta la declaración en silencio), todo
  token que existe se usa, y cada token `-rgb` es su color en números.
- **Nada de JavaScript ni de estilos en línea** (la política de contenido de
  `security/headers.py` los bloquearía en el navegador, no en los tests). El largo de una
  barra es una clase de `sizes.css` (`wd-w-42`), no un `style="width: 42%"`.
- **Cada script es un módulo** (`type="module"`): un módulo tiene su propio ámbito, y dos
  scripts clásicos que declaraban el mismo nombre (`const toggle`) en la misma página hacían
  que el segundo no se ejecutara. Solo tres son clásicos, a propósito: el de Bootstrap (de
  terceros) y los dos que aplican antes de pintar la sidebar contraída y el tema.
- **Nada de Internet:** TicketNode funciona sin conexión, así que no hay recursos externos.
- **Todo parcial incluido existe.**
"""

import re
from pathlib import Path

import pytest

PACKAGE = Path(__file__).resolve().parent.parent / "src" / "ticketnode"
TEMPLATES = PACKAGE / "templates"
STATIC = PACKAGE / "static"
TOKENS_FILE = "app.css"

_COLOR = re.compile(
    r"(?<![\w&])#(?:[0-9a-fA-F]{8}|[0-9a-fA-F]{6}|[0-9a-fA-F]{3,4})\b"
    r"|\b(?:rgba?|hsla?)\(\s*\d"
)
# En una hoja, además: los tres números de un color para Bootstrap y los nombres de color
# (`var(--wd-purple)` no cuenta: el nombre va pegado a un guion). Los tres números de un
# color nunca cierran un paréntesis: los de `cubic-bezier(0.2, 0, 0, 1)` no son un color.
_SHEET_COLOR = re.compile(
    _COLOR.pattern
    + r"|(?<![\w.])\d{1,3},\s*\d{1,3},\s*\d{1,3}(?![\w.%]|\s*\))"
    + r"|(?<![\w-])(?:white|black|red|green|blue|gray|grey|silver|yellow|orange|purple|pink|navy)(?![\w-])",
    re.IGNORECASE,
)
_TOKEN_USE = re.compile(r"var\(\s*(--wd-[\w-]+)")
_TOKEN_DEFINITION = re.compile(r"^\s*(--wd-[\w-]+)\s*:\s*([^;]+);", re.MULTILINE)
_INLINE_SCRIPT = re.compile(r"<script(?![^>]*\bsrc=)[^>]*>")
_EVENT_HANDLER = re.compile(r"<[^<>{}]*\son[a-z]+\s*=")
_EXTERNAL = re.compile(r"(?:src|href|action)=[\"']https?://|url\([\"']?https?://|@import")
_INLINE_STYLE = re.compile(r"<[^<>{}]*\sstyle\s*=|<style\b")
_SCRIPT_TAG = re.compile(r"<script\b[^>]*>", re.DOTALL)
_SCRIPT_STYLE = re.compile(r"setAttribute\(\s*[\"']style|\.style\.cssText|style\s*=\s*[\"']")
# Los tres scripts clásicos (ver el docstring), con la plantilla que los carga.
CLASSIC_SCRIPTS = {
    "layouts/app.html": {"vendor/bootstrap/js/bootstrap.bundle.min.js", "js/common/sidebar-state.js"},
    "layouts/base.html": {"js/common/theme-state.js"},
}
_INCLUDE = re.compile(r"\{%-?\s*(?:include|extends|from|import)\s+[\"']([^\"']+)[\"']")


def _templates() -> list[Path]:
    return sorted(TEMPLATES.rglob("*.html"))


def _own(pattern: str) -> list[Path]:
    """Los archivos estáticos propios (los de `vendor` son de terceros y no se tocan)."""
    return sorted(p for p in STATIC.rglob(pattern) if "vendor" not in p.parts)


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _matching(paths, pattern) -> list[str]:
    return [p.relative_to(PACKAGE).as_posix() for p in paths if pattern.search(_read(p))]


def test_there_are_files_to_check():
    assert len(_templates()) > 50
    assert len(_own("*.css")) >= 8
    assert len(_own("*.js")) >= 8


def test_templates_and_scripts_write_no_colors():
    assert _matching(_templates() + _own("*.js"), _COLOR) == []


@pytest.mark.parametrize(
    "sheet", [p for p in _own("*.css") if p.name != TOKENS_FILE], ids=lambda p: p.name
)
def test_style_sheets_use_tokens(sheet):
    found = _SHEET_COLOR.findall(_without_comments(_read(sheet)))

    assert found == [], (
        f"{sheet.name} escribe colores a mano ({', '.join(found)}): usa un token --wd-* y, "
        "si falta, defínelo en app.css."
    )


def _without_comments(css: str) -> str:
    return re.sub(r"/\*.*?\*/", "", css, flags=re.DOTALL)


def _tokens_sheet() -> str:
    return _without_comments(_read(STATIC / "css" / TOKENS_FILE))


# Dónde empieza cada tema en `app.css`: el claro, el de referencia, define todos los tokens; el
# oscuro (`v1.1.0`) da otro valor a cada token de color.
LIGHT_BLOCK = ":root {"
DARK_BLOCK = ':root[data-wd-theme="dark"] {'


def _theme_block(selector: str = LIGHT_BLOCK) -> str:
    sheet = _tokens_sheet()
    start = sheet.index(selector)

    return sheet[start : sheet.index("\n}", start)]


def _defined_tokens(selector: str = LIGHT_BLOCK) -> dict[str, str]:
    return {
        name: " ".join(value.split()) for name, value in _TOKEN_DEFINITION.findall(_theme_block(selector))
    }


def test_the_tokens_file_only_writes_colors_in_tokens():
    # Cada declaración (puede ocupar varias líneas, como una sombra).
    stray = [
        declaration.strip()
        for declaration in re.split(r"[;{}]", _tokens_sheet())
        if _SHEET_COLOR.search(declaration) and not declaration.strip().startswith("--wd-")
    ]

    assert stray == []


def _token_uses() -> dict[str, set[str]]:
    uses: dict[str, set[str]] = {}

    for path in _own("*.css") + _own("*.js") + _templates():
        for name in _TOKEN_USE.findall(_read(path)):
            uses.setdefault(name, set()).add(path.name)

    return uses


def test_every_token_that_is_used_exists():
    defined = _defined_tokens()
    missing = {name: sorted(files) for name, files in _token_uses().items() if name not in defined}

    assert missing == {}


def test_every_token_is_used():
    assert sorted(set(_defined_tokens()) - set(_token_uses())) == []


@pytest.mark.parametrize("selector", [LIGHT_BLOCK, DARK_BLOCK], ids=["claro", "oscuro"])
def test_every_rgb_token_is_its_color_in_numbers(selector):
    """Bootstrap pide algunos colores como tres números (`--bs-primary-rgb`). Si un día
    cambia `--wd-primary` y no su `-rgb`, las transparencias de Bootstrap tendrían el color
    antiguo: los dos deben decir lo mismo, en cada tema."""
    tokens = _defined_tokens(selector)
    triplets = {name: value for name, value in tokens.items() if name.endswith("-rgb")}

    assert len(triplets) >= 8

    for name, value in triplets.items():
        color = tokens[name.removesuffix("-rgb")]

        assert re.fullmatch(r"#[0-9a-f]{6}", color), f"{name}: {color} no es un #rrggbb"
        expected = ", ".join(str(int(color[i : i + 2], 16)) for i in (1, 3, 5))

        assert value == expected, f"{name} es {value} y {color} es {expected}"


def test_bootstrap_takes_its_colors_from_the_tokens():
    """`theme.css` solo traduce: cada color de Bootstrap que fija sale de un token."""
    theme = _without_comments(_read(STATIC / "css" / "theme.css"))
    colors = re.findall(r"(--bs-[\w-]*(?:color|bg|rgb|primary|success|warning|danger)[\w-]*)\s*:\s*([^;]+);", theme)

    assert len(colors) > 40

    for name, value in colors:
        assert value.strip() == "transparent" or "var(--wd-" in value, f"{name}: {value}"


# Los colores del tema claro, el de referencia. Cambiar uno es una decisión de diseño
# (docs/11, 41.1): se cambia aquí y en app.css a la vez, nunca de paso.
LIGHT_THEME = {
    "--wd-primary": "#2a55b0",
    "--wd-primary-hover": "#234894",
    "--wd-primary-active": "#1c3a78",
    "--wd-on-primary": "#ffffff",
    "--wd-primary-soft": "#e9eef7",
    "--wd-background": "#eef0ed",
    "--wd-surface": "#f8f8f5",
    "--wd-text-primary": "#262d38",
    "--wd-text-secondary": "#586273",
    "--wd-text-secondary-on-background": "#515b6b",
    "--wd-text-placeholder": "#8a93a1",
    "--wd-border": "#d9dcde",
    "--wd-border-strong": "#c2c7cc",
    "--wd-border-control": "#7a8492",
    "--wd-border-control-hover": "#586273",
    "--wd-border-hover": "#b5bcc4",
    "--wd-border-translucent": "rgb(0 0 0 / 17.6%)",
    "--wd-control-bg": "#f8f8f5",
    "--wd-control-hover-bg": "#e7eae7",
    "--wd-control-active-bg": "#dfe2e3",
    "--wd-control-focus-bg": "#eef0ef",
    "--wd-row-hover-bg": "#f1f2ef",
    "--wd-icon-bg": "#e1e8f4",
    "--wd-icon-muted-bg": "#e3e6e8",
    "--wd-focus-ring": "#2a55b0",
    "--wd-chart-second": "#1f857c",
    "--wd-success": "#2f8f57",
    "--wd-warning": "#d9922e",
    "--wd-danger": "#d25252",
    "--wd-danger-strong": "#c03a3a",
    "--wd-danger-hover": "#a33030",
    "--wd-danger-active": "#852727",
    "--wd-success-strong": "#2b7547",
    "--wd-success-hover": "#235f3a",
    "--wd-success-active": "#1b4a2d",
    "--wd-danger-text": "#a53030",
    "--wd-success-soft": "#dff0e4",
    "--wd-warning-soft": "#f8edcf",
    "--wd-danger-soft": "#f7e1df",
    "--wd-purple": "#7350c0",
    "--wd-purple-soft": "#f1eef7",
    "--wd-tone-gray-bg": "#e0e4e8",
    "--wd-tone-gray-text": "#4b5563",
    "--wd-tone-gray-strong": "#68727f",
    "--wd-tone-gray-subtle": "#f2f3f2",
    "--wd-tone-gray-border": "#dde1e4",
    "--wd-tone-slate-bg": "#d7e0ec",
    "--wd-tone-slate-text": "#36506f",
    "--wd-tone-slate-strong": "#5b7697",
    "--wd-tone-blue-bg": "#dbe6f6",
    "--wd-tone-blue-text": "#274b94",
    "--wd-tone-blue-strong": "#2a55b0",
    "--wd-tone-blue-subtle": "#e9eef7",
    "--wd-tone-blue-border": "#c0d0ea",
    "--wd-tone-purple-bg": "#e8e3f5",
    "--wd-tone-purple-text": "#553a96",
    "--wd-tone-purple-strong": "#7350c0",
    "--wd-tone-amber-bg": "#f7ebcb",
    "--wd-tone-amber-text": "#7d4c17",
    "--wd-tone-amber-strong": "#b3721d",
    "--wd-tone-amber-subtle": "#fbf6e6",
    "--wd-tone-amber-border": "#ecd9a3",
    "--wd-tone-orange-bg": "#f8e4d3",
    "--wd-tone-orange-text": "#8a431f",
    "--wd-tone-orange-strong": "#cc6228",
    "--wd-tone-green-bg": "#dbeee1",
    "--wd-tone-green-text": "#27613d",
    "--wd-tone-green-strong": "#2f8f57",
    "--wd-tone-green-subtle": "#eef6f0",
    "--wd-tone-green-border": "#bcdfc8",
    "--wd-tone-red-bg": "#f6dedc",
    "--wd-tone-red-text": "#8f2f2f",
    "--wd-tone-red-strong": "#d25252",
    "--wd-tone-red-subtle": "#faf0ef",
    "--wd-tone-red-border": "#eec4c1",
    "--wd-sidebar-bg": "#1c2533",
    "--wd-sidebar-text": "#cbd3de",
    "--wd-sidebar-text-strong": "#f8f9fb",
    "--wd-sidebar-hover-bg": "rgb(255 255 255 / 7%)",
    "--wd-sidebar-active-bg": "rgb(91 141 239 / 18%)",
    "--wd-sidebar-active-accent": "#5b8def",
    "--wd-sidebar-focus": "#9dc0f5",
    "--wd-sidebar-separator": "rgb(255 255 255 / 10%)",
    "--wd-code-text": "#a52f64",
    "--wd-backdrop": "#000000",
    "--wd-primary-rgb": "42, 85, 176",
    "--wd-primary-hover-rgb": "35, 72, 148",
    "--wd-background-rgb": "238, 240, 237",
    "--wd-text-primary-rgb": "38, 45, 56",
    "--wd-text-secondary-rgb": "88, 98, 115",
    "--wd-success-rgb": "47, 143, 87",
    "--wd-warning-rgb": "217, 146, 46",
    "--wd-danger-rgb": "210, 82, 82",
    "--wd-shadow-xs": "0 1px 2px rgb(15 23 42 / 5%)",
    "--wd-shadow-sm": "0 1px 2px rgb(15 23 42 / 4%), 0 1px 3px rgb(15 23 42 / 6%)",
    "--wd-shadow-md": "0 2px 4px -2px rgb(15 23 42 / 6%), 0 6px 16px -4px rgb(15 23 42 / 10%)",
    "--wd-shadow": "0 1px 2px rgb(15 23 42 / 4%), 0 8px 24px rgb(15 23 42 / 6%)",
    "--wd-shadow-lg": "0 4px 8px -4px rgb(15 23 42 / 8%), 0 20px 40px -12px rgb(15 23 42 / 22%)",
    "--wd-brand-glow": "rgb(59 130 246 / 32%)",
    "--wd-brand-glow-accent": "rgb(6 182 212 / 22%)",
    "--wd-on-brand-muted": "#b8c4d6",
}

# Los colores del tema oscuro (`v1.1.0`, entrega 3), derivados del claro (docs/11, 41.1): el
# azul principal se aclara y el texto sobre él pasa a ser oscuro, las tarjetas suben un escalón
# sobre el fondo y cada tono es un fondo oscuro de su matiz con el texto claro. Como en el claro,
# cambiar uno es una decisión de diseño que se escribe aquí y en app.css a la vez.
DARK_THEME = {
    "--wd-primary": "#60a5fa",
    "--wd-primary-hover": "#93c5fd",
    "--wd-primary-active": "#bfdbfe",
    "--wd-on-primary": "#0b1220",
    "--wd-primary-soft": "#172554",
    "--wd-background": "#0f172a",
    "--wd-surface": "#1e293b",
    "--wd-text-primary": "#e2e8f0",
    "--wd-text-secondary": "#a3b1c6",
    "--wd-text-secondary-on-background": "#94a3b8",
    "--wd-text-placeholder": "#64748b",
    "--wd-border": "#334155",
    "--wd-border-strong": "#475569",
    "--wd-border-control": "#71829b",
    "--wd-border-control-hover": "#94a3b8",
    "--wd-border-hover": "#526079",
    "--wd-border-translucent": "rgb(255 255 255 / 15%)",
    "--wd-control-bg": "#1e293b",
    "--wd-control-hover-bg": "#334155",
    "--wd-control-active-bg": "#475569",
    "--wd-control-focus-bg": "#1a2538",
    "--wd-row-hover-bg": "#243146",
    "--wd-icon-bg": "#1e3a8a",
    "--wd-icon-muted-bg": "#334155",
    "--wd-focus-ring": "#60a5fa",
    "--wd-chart-second": "#2dd4bf",
    "--wd-success": "#22c55e",
    "--wd-warning": "#f59e0b",
    "--wd-danger": "#f87171",
    "--wd-danger-strong": "#f87171",
    "--wd-danger-hover": "#fca5a5",
    "--wd-danger-active": "#fecaca",
    "--wd-success-strong": "#4ade80",
    "--wd-success-hover": "#86efac",
    "--wd-success-active": "#bbf7d0",
    "--wd-danger-text": "#fca5a5",
    "--wd-success-soft": "#052e16",
    "--wd-warning-soft": "#451a03",
    "--wd-danger-soft": "#450a0a",
    "--wd-purple": "#a78bfa",
    "--wd-purple-soft": "#352452",
    "--wd-tone-gray-bg": "#334155",
    "--wd-tone-gray-text": "#cbd5e1",
    "--wd-tone-gray-strong": "#94a3b8",
    "--wd-tone-gray-subtle": "#1a2436",
    "--wd-tone-gray-border": "#334155",
    "--wd-tone-slate-bg": "#253a57",
    "--wd-tone-slate-text": "#c3d4ec",
    "--wd-tone-slate-strong": "#7f9cc4",
    "--wd-tone-blue-bg": "#1e3a8a",
    "--wd-tone-blue-text": "#bfdbfe",
    "--wd-tone-blue-strong": "#60a5fa",
    "--wd-tone-blue-subtle": "#172554",
    "--wd-tone-blue-border": "#1e40af",
    "--wd-tone-purple-bg": "#4c1d95",
    "--wd-tone-purple-text": "#ddd6fe",
    "--wd-tone-purple-strong": "#a78bfa",
    "--wd-tone-amber-bg": "#713f12",
    "--wd-tone-amber-text": "#fde68a",
    "--wd-tone-amber-strong": "#f59e0b",
    "--wd-tone-amber-subtle": "#3b2106",
    "--wd-tone-amber-border": "#854d0e",
    "--wd-tone-orange-bg": "#7c2d12",
    "--wd-tone-orange-text": "#fed7aa",
    "--wd-tone-orange-strong": "#fb923c",
    "--wd-tone-green-bg": "#14532d",
    "--wd-tone-green-text": "#bbf7d0",
    "--wd-tone-green-strong": "#4ade80",
    "--wd-tone-green-subtle": "#052e16",
    "--wd-tone-green-border": "#166534",
    "--wd-tone-red-bg": "#7f1d1d",
    "--wd-tone-red-text": "#fecaca",
    "--wd-tone-red-strong": "#f87171",
    "--wd-tone-red-subtle": "#450a0a",
    "--wd-tone-red-border": "#991b1b",
    "--wd-sidebar-bg": "#0a101d",
    "--wd-sidebar-text": "#cbd5e1",
    "--wd-sidebar-text-strong": "#ffffff",
    "--wd-sidebar-hover-bg": "rgb(255 255 255 / 7%)",
    "--wd-sidebar-active-bg": "rgb(96 165 250 / 16%)",
    "--wd-sidebar-active-accent": "#60a5fa",
    "--wd-sidebar-focus": "#93c5fd",
    "--wd-sidebar-separator": "rgb(255 255 255 / 10%)",
    "--wd-code-text": "#f9a8d4",
    "--wd-backdrop": "#000000",
    "--wd-primary-rgb": "96, 165, 250",
    "--wd-primary-hover-rgb": "147, 197, 253",
    "--wd-background-rgb": "15, 23, 42",
    "--wd-text-primary-rgb": "226, 232, 240",
    "--wd-text-secondary-rgb": "163, 177, 198",
    "--wd-success-rgb": "34, 197, 94",
    "--wd-warning-rgb": "245, 158, 11",
    "--wd-danger-rgb": "248, 113, 113",
    "--wd-shadow-xs": "0 1px 2px rgb(0 0 0 / 30%)",
    "--wd-shadow-sm": "0 1px 2px rgb(0 0 0 / 30%), 0 1px 3px rgb(0 0 0 / 25%)",
    "--wd-shadow-md": "0 2px 4px -2px rgb(0 0 0 / 35%), 0 6px 16px -4px rgb(0 0 0 / 40%)",
    "--wd-shadow": "0 1px 2px rgb(0 0 0 / 30%), 0 8px 24px rgb(0 0 0 / 35%)",
    "--wd-shadow-lg": "0 4px 8px -4px rgb(0 0 0 / 40%), 0 20px 40px -12px rgb(0 0 0 / 60%)",
    "--wd-brand-glow": "rgb(59 130 246 / 32%)",
    "--wd-brand-glow-accent": "rgb(6 182 212 / 22%)",
    "--wd-on-brand-muted": "#b8c4d6",
}


def test_every_data_table_reads_as_cards_on_a_phone():
    """Toda tabla lleva `table-stack`, para que common/table-stack.js la convierta en tarjetas
    en el móvil. Las excepciones son el listado de tickets, que tiene sus propias tarjetas, y
    las horas de llegada de los reportes (`report-heat`): un gráfico en cuadrícula, que se
    entiende entero o no se entiende, y se desplaza a lo ancho."""
    missing = [
        path.relative_to(TEMPLATES).as_posix()
        for path in _templates()
        if path.relative_to(TEMPLATES).as_posix() != "tickets/list/_results.html"
        for tag in re.findall(r"<table\b[^>]*>", _read(path))
        if "table-stack" not in tag and "report-heat" not in tag
    ]

    assert missing == []


def test_empty_lists_use_the_common_component():
    """Los vacíos de pantalla usan `empty_state` (`_ui_macros.html`), no un recuadro suelto."""
    loose = re.compile(r"""class="[^"]*text-center text-secondary border rounded""")

    assert _matching(_templates(), loose) == []


def test_the_light_theme_is_the_approved_one():
    tokens = _defined_tokens()
    colors = {name: value for name, value in tokens.items() if _SHEET_COLOR.search(value)}

    assert colors == LIGHT_THEME


def test_the_dark_theme_is_the_approved_one():
    assert _defined_tokens(DARK_BLOCK) == DARK_THEME


def test_the_dark_theme_gives_every_colour_a_value_and_nothing_else():
    """Cada token de color del tema claro tiene su valor oscuro (aunque coincida: así uno nuevo
    no se puede olvidar), y el bloque oscuro no redefine tamaños, radios ni tiempos."""
    assert list(DARK_THEME) == list(LIGHT_THEME)


@pytest.mark.parametrize("selector", [LIGHT_BLOCK, DARK_BLOCK])
def test_a_secondary_button_is_never_painted_like_a_field(selector):
    """Los campos de la aplicación toman el fondo (Bootstrap los pinta con `--bs-body-bg`, que
    es `--wd-background`) y los botones secundarios, `--wd-control-bg`: el color de la
    superficie, como el blanco del tema claro. En el oscuro llegó a valer lo mismo que el fondo
    y un botón se confundía con un campo (`v1.1.0`, entrega 5)."""
    tokens = _defined_tokens(selector)

    assert "--bs-body-bg: var(--wd-background);" in _read(STATIC / "css" / "theme.css")
    assert tokens["--wd-control-bg"] == tokens["--wd-surface"]
    assert tokens["--wd-control-bg"] != tokens["--wd-background"]


def test_templates_have_no_inline_javascript():
    assert _matching(_templates(), _INLINE_SCRIPT) == []
    assert _matching(_templates(), _EVENT_HANDLER) == []


def test_nothing_is_loaded_from_the_internet():
    assert _matching(_templates() + _own("*.css") + _own("*.js"), _EXTERNAL) == []


def test_every_referenced_template_exists():
    missing = sorted(
        f"{path.relative_to(TEMPLATES).as_posix()} → {name}"
        for path in _templates()
        for name in _INCLUDE.findall(_read(path))
        if not (TEMPLATES / name).is_file()
    )

    assert missing == []


def test_templates_have_no_inline_styles():
    assert _matching(_templates(), _INLINE_STYLE) == []


def test_scripts_never_write_inline_styles():
    assert _matching(_own("*.js"), _SCRIPT_STYLE) == []


def test_every_script_is_a_module_except_the_three_classic_ones():
    classic = sorted(
        f"{path.relative_to(TEMPLATES).as_posix()}: {re.search(r"filename='([^']+)'", tag).group(1)}"
        for path in _templates()
        for tag in _SCRIPT_TAG.findall(_read(path))
        if 'type="module"' not in tag
    )

    assert classic == sorted(
        f"{template}: {name}" for template, names in CLASSIC_SCRIPTS.items() for name in names
    )


def test_the_size_classes_cover_every_percentage():
    sheet = _read(STATIC / "css" / "sizes.css")

    for axis, prop in (("w", "width"), ("h", "height")):
        for percent in range(101):
            assert f".wd-{axis}-{percent} {{ {prop}: {percent}%; }}" in sheet, (axis, percent)


_BRAND_IMAGE = re.compile(r"<img\b[^>]*img/brand/(ticketnode-[\w-]+)\.svg[^>]*>")


def test_a_brand_image_on_a_surface_that_changes_with_the_theme_has_both_variants():
    """La variante principal va sobre fondos claros y la inversa sobre oscuros (docs/11, 41.1).
    Una imagen principal (sin `-inverse`) está donde el fondo cambia con el tema: lleva
    `wd-brand-light` y, junto a ella, la inversa con `wd-brand-dark` (app.css oculta la que no
    toca). Las dos con `loading="lazy"`, para que la oculta no se descargue. Las inversas sueltas
    van sobre fondos que son oscuros en los dos temas (la barra lateral, el panel del Login)."""
    problems = []

    for path in _templates():
        text = _read(path)
        name = path.relative_to(TEMPLATES).as_posix()

        for tag in _BRAND_IMAGE.finditer(text):
            image = tag.group(1)
            lazy = 'loading="lazy"' in tag.group(0)

            if image.endswith("-inverse"):
                if "wd-brand-dark" in tag.group(0) and not lazy:
                    problems.append(f"{name}: {image} sin loading=lazy")
                continue

            if "wd-brand-light" not in tag.group(0) or not lazy:
                problems.append(f"{name}: {image} sin wd-brand-light o sin loading=lazy")

            partner = re.search(
                rf'<img\b[^>]*wd-brand-dark[^>]*img/brand/{image}-inverse\.svg[^>]*>', text
            )

            if partner is None:
                problems.append(f"{name}: {image} sin su variante inversa con wd-brand-dark")

    assert problems == []


def test_the_hidden_brand_variant_is_chosen_by_the_theme_attribute():
    sheet = _tokens_sheet()

    assert ':root:not([data-wd-theme="dark"]) .wd-brand-dark' in sheet
    assert ':root[data-wd-theme="dark"] .wd-brand-light' in sheet


def test_only_the_base_layout_writes_the_document_skeleton():
    """La cabecera (los favicons, la codificación, el `viewport`) se escribe una sola vez:
    el layout principal, el inicio de sesión, el cambio de contraseña obligatorio y las
    páginas de error heredan de `layouts/base.html`."""
    skeletons = [
        path.relative_to(TEMPLATES).as_posix()
        for path in _templates()
        if "<!doctype" in _read(path).lower()
    ]

    assert skeletons == ["layouts/base.html"]


def test_the_collapsed_sidebar_is_applied_before_the_page_is_painted():
    """Si la preferencia se aplicara al final de la página, la barra se pintaría ancha y se
    encogería con su transición en cada navegación. El script va en el `<head>`, clásico y
    sin `defer`: se ejecuta antes del primer pintado."""
    layout = _read(TEMPLATES / "layouts" / "app.html")
    head = layout[: layout.index("{% block body %}")]
    (tag,) = [t for t in _SCRIPT_TAG.findall(head) if "sidebar-state.js" in t]

    assert not re.search(r"\b(?:defer|async|type=)", tag)
    assert "documentElement" in _read(STATIC / "js" / "common" / "sidebar-state.js")
    assert "document.body.classList" not in _read(STATIC / "js" / "common" / "layout.js")


def test_the_theme_is_applied_before_the_page_is_painted():
    """El script del tema va en el `<head>` del layout base (así también lo aplican el Login y
    las páginas de error), clásico y sin `defer`, antes de las hojas de estilo; y pone en
    `<html>` los dos atributos: el de los tokens de TicketNode y el del modo oscuro de Bootstrap."""
    base = _read(TEMPLATES / "layouts" / "base.html")
    head = base[: base.index("{% block head %}")]
    (tag,) = [t for t in _SCRIPT_TAG.findall(head) if "theme-state.js" in t]
    script = _read(STATIC / "js" / "common" / "theme-state.js")

    assert not re.search(r"\b(?:defer|async|type=)", tag)
    assert 'setAttribute("data-wd-theme"' in script
    assert 'setAttribute("data-bs-theme"' in script
    assert "document.body" not in script
