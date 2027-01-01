"""Qué pruebas corresponden a lo que cambió: `python -m pytest --changed`.

Mientras se desarrolla no hace falta la suite entera. Esta opción mira qué archivos cambiaron
respecto de `main` (confirmados o no) y deja solo:

- las pruebas de las áreas a las que pertenecen (`areas.py`);
- los módulos de prueba que cambiaron;
- los recorridos en el navegador de esas pantallas, si cambió algo que se ve;
- las migraciones, si cambió un modelo o una migración;
- las que vigilan el conjunto y tardan segundos (`ALWAYS`).

Un archivo que usa toda la aplicación (la configuración, una plantilla base, los tokens) no
pertenece a ningún área: se anuncia al empezar como «compartido» y lo cubre la suite completa,
que se ejecuta al cerrar cada versión.
"""

import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from tests.areas import AREAS

ROOT = Path(__file__).resolve().parent.parent

# El área (o áreas) de cada carpeta de la aplicación, con el mismo nombre en `src/ticketnode`,
# `templates` y `static/js`.
FOLDERS: dict[str, tuple[str, ...]] = {
    "absences": ("absences",),
    "account": ("auth",),
    "admin": ("platform",),
    "assets": ("assets",),
    "audit": ("platform",),
    "auth": ("auth",),
    "backups": ("backups",),
    "canned_replies": ("catalogs",),
    "catalogs": ("catalogs",),
    "cli": ("platform", "seeds"),
    "dashboard": ("dashboards",),
    "groups": ("groups",),
    "imports": ("assets",),
    "knowledge": ("knowledge",),
    "main": ("dashboards",),
    "notifications": ("notifications",),
    "projects": ("projects",),
    "recurring_tickets": ("tickets", "sla"),
    "ticket_rules": ("tickets", "notifications"),
    "reassignment": ("tickets",),
    "replies": ("catalogs",),
    "reports": ("reports",),
    "seeds": ("seeds",),
    "sla": ("sla",),
    "system": ("backups",),
    "tasks": ("projects",),
    "tickets": ("tickets",),
    "users": ("users",),
    "workload": ("dashboards",),
}
# Las que usa toda la aplicación.
SHARED_FOLDERS = {"common", "errors", "layouts", "models", "security", "static", "templates"}

# Archivos sueltos que sí son de un área.
FILES: dict[str, tuple[str, ...]] = {
    "src/ticketnode/worktime.py": ("sla",),
    "src/ticketnode/scheduler.py": ("sla",),
    "src/ticketnode/retention.py": ("backups",),
    "src/ticketnode/exports.py": ("reports",),
    "src/ticketnode/attached_files.py": ("tickets", "projects"),
    "src/ticketnode/rich_text.py": ("projects",),
    "src/ticketnode/system_actor.py": ("projects",),
}
_PROJECT_MODELS = (
    "actualizacion_estado", "automatizacion", "campo", "dependencia", "documento_proyecto", "etiqueta", "historial_proyecto", "linea_base",
    "plantilla", "portafolio", "proyecto", "registro_raid", "sprint", "tarea", "tarea_recurrente",
    "tipo_proyecto", "tipo_tarea", "vista_guardada",
)
MODELS: dict[str, tuple[str, ...]] = {
    "activo": ("assets",),
    "article": ("knowledge",),
    "ausencia": ("absences",),
    "grupo": ("groups",),
    "notificacion": ("notifications",),
    "periodo_sla": ("sla",),
    "politica_sla": ("sla",),
    "respuesta_predefinida": ("catalogs",),
    "matriz_prioridad": ("catalogs", "tickets"),
    "formulario_requerimiento": ("catalogs", "tickets"),
    "calendario_laboral": ("sla",),
} | dict.fromkeys(_PROJECT_MODELS, ("projects",))
# Las hojas de estilo que empiezan así son de esas pantallas; las demás, de toda la aplicación.
STYLES: dict[str, tuple[str, ...]] = {
    "project": ("projects",),
    "knowledge": ("knowledge",),
    "reports": ("reports",),
    "ticket": ("tickets",),
    "files": ("tickets",),
    "workload": ("dashboards",),
    "dashboard": ("dashboards",),
}

ALWAYS = (
    "test_confirm_modals",
    "test_contrast",
    "test_data_integrity",
    "test_docs_coherence",
    "test_frontend_conventions",
    "test_permission_matrix",
    "test_route_protection",
    "test_route_roles",
)
# Los recorridos de cada área en el navegador; las demás usan los de todas las pantallas.
_ABSENCE_BROWSERS = ("test_browser", "test_browser_absences")
_WORKLOAD_BROWSERS = ("test_browser", "test_browser_workload")
_BROWSERS = {
    ("projects",): tuple(
        name for name in AREAS["browser"] if name not in _ABSENCE_BROWSERS + _WORKLOAD_BROWSERS
    ),
    ("absences",): _ABSENCE_BROWSERS,
    ("dashboards",): _WORKLOAD_BROWSERS,
}


@dataclass
class Selection:
    areas: set[str] = field(default_factory=set)
    modules: set[str] = field(default_factory=lambda: set(ALWAYS))
    shared: list[str] = field(default_factory=list)

    def includes(self, module: str, area: str) -> bool:
        return module in self.modules or area in self.areas


def changed_files(base: str) -> list[str]:
    """Lo que cambió desde que la rama salió de `base`, esté confirmado o no."""
    def git(*args):
        done = subprocess.run(
            ["git", "-c", "core.quotepath=off", *args],
            cwd=ROOT, capture_output=True, text=True, encoding="utf-8", check=True,
        )

        return done.stdout.splitlines()

    start = git("merge-base", "HEAD", base)[0]

    return sorted(
        {*git("diff", "--name-only", start), *git("ls-files", "--others", "--exclude-standard")}
    )


def select(paths: list[str]) -> Selection:
    selection = Selection()

    for path in paths:
        if path.startswith("tests/"):
            name = Path(path).stem

            if name.startswith("test_"):
                selection.modules.add(name)
            else:
                selection.shared.append(path)
        elif path.startswith("migrations/"):
            selection.modules.add("test_migrations")
        elif path.startswith("src/ticketnode/"):
            _select_source(selection, path)

    return selection


def _select_source(selection: Selection, path: str) -> None:
    areas = _areas_of(path)

    if "/models/" in path:
        selection.modules.add("test_migrations")

    if not areas:
        selection.shared.append(path)
        return

    selection.areas.update(areas)

    # Lo que se ve se comprueba además en el navegador.
    if "/templates/" in path or "/static/" in path:
        selection.modules.update(_BROWSERS.get(areas, ("test_browser",)))


def _areas_of(path: str) -> tuple[str, ...]:
    if path in FILES:
        return FILES[path]

    if match := re.fullmatch(r"src/ticketnode/models/(\w+)\.py", path):
        return MODELS.get(match[1], ())

    if match := re.fullmatch(r"src/ticketnode/static/css/([a-z]+)[\w-]*\.css", path):
        return STYLES.get(match[1].removesuffix("s") if match[1] == "projects" else match[1], ())

    folder = re.match(r"src/ticketnode/(?:templates/|static/js/)?(\w+)/", path)

    return FOLDERS.get(folder[1], ()) if folder else ()
