import copy
import functools
import os
import shutil
from datetime import timedelta
from pathlib import Path

import pytest
from argon2 import PasswordHasher
from flask.testing import FlaskClient
from jinja2 import FileSystemBytecodeCache

from src.ticketnode import create_app
from src.ticketnode.extensions import db
from src.ticketnode.models import Categoria, Prioridad, Role, Ubicacion, User
from src.ticketnode.security import hash_password, passwords
from src.ticketnode.seeds import seed_catalogs, seed_demo_tickets, seed_roles
from src.ticketnode.sla import periods
from tests.areas import AREA_BY_MODULE
from tests.changes import changed_files, select
from tests.database import (
    checked_database_url,
    create_schema,
    drop_leftovers,
    drop_schema,
    drop_shared_snapshots,
    empty_tables,
    ready_snapshot,
    replay,
    restore_snapshot,
    reusable_engine_options,
)
from tests.demo_data import NOW, prepare
from tests.seed_helpers import content_snapshot, date_snapshot
from tests.sla_helpers import FakeClock

TEST_PASSWORD = "TicketNodeTest123!"

# Argon2id barato, solo en la suite. El de producción (64 MiB, 3 pasadas y 4 hilos) tarda
# unos 55 ms por verificación y, con seis procesos a la vez, sus hilos compiten por los
# núcleos: medido, los logins de los tests eran una cuarta parte del tiempo de algunas
# áreas. Sigue siendo Argon2id de verdad (el login recorre el mismo código) y no toca la
# producción: `tests/test_passwords.py` comprueba los parámetros de `build_password_hasher`,
# y los comandos que las pruebas de migraciones lanzan en otro proceso usan los reales.
passwords.password_hasher = PasswordHasher(time_cost=1, memory_cost=1024, parallelism=1)


@functools.cache
def _test_password_hash() -> str:
    """El hash Argon2id de `TEST_PASSWORD`, calculado una sola vez por proceso.

    Cada usuario de prueba usa el mismo: calcularlo de nuevo costaría unos 50 ms por
    usuario. Es un hash real de Argon2id con los parámetros por defecto, así que el
    login de los tests sigue verificándolo con el código de producción.
    """
    return hash_password(TEST_PASSWORD)


def _app_config(uploads_dir) -> dict:
    # `checked_database_url` es la protección crítica: se llama siempre antes de
    # construir una aplicación que pueda borrar o crear tablas.
    database_url = checked_database_url()

    return {
        "TESTING": True,
        "APP_ENV": "testing",
        "SECRET_KEY": "test-secret-key",
        "SQLALCHEMY_DATABASE_URI": database_url,
        # Las conexiones se reutilizan entre tests y entre aplicaciones (abrir una cuesta
        # unos 54 ms en Windows; ver `tests/database.py`).
        # La caché de consultas ya traducidas a SQL es amplia: dura todo el proceso.
        "SQLALCHEMY_ENGINE_OPTIONS": reusable_engine_options(database_url) | {"query_cache_size": 4000},
        "WTF_CSRF_ENABLED": False,
        "SESSION_COOKIE_SECURE": False,
    } | _storage_config(uploads_dir)


def _storage_config(uploads_dir) -> dict:
    """Las carpetas de un test: temporales y solo suyas."""
    return {
        # Los adjuntos de los tests van a un directorio temporal: nunca
        # tocan `instance/uploads`.
        "UPLOADS_DIR": str(uploads_dir),
        # Igual con los respaldos: nunca llegan a `instance/backups`.
        "BACKUPS_DIR": str(Path(uploads_dir).parent / "backups"),
        # Ni el latido del planificador ni la lectura de los logs tocan `instance/`.
        "SCHEDULER_HEARTBEAT_FILE": str(Path(uploads_dir).parent / "scheduler-heartbeat.json"),
        "LOG_DIR": str(Path(uploads_dir).parent / "logs"),
    }


class ClosingClient(FlaskClient):
    """El cliente de pruebas, con cada respuesta ya leída y cerrada.

    Por defecto, el de Werkzeug deja la respuesta abierta hasta que alguien llama a
    `close()`: una descarga (`send_file`) dejaba su archivo abierto hasta que lo recogía el
    recolector de basura (`ResourceWarning: unclosed file`), y en Windows un archivo abierto
    no se puede borrar, así que la limpieza de la carpeta temporal podía fallar al azar.
    Leer la respuesta entera al recibirla (`buffered`) la cierra en el acto; el contenido es
    el mismo. Por lo mismo se cierra el cuerpo de la petición: el de una subida grande viaja
    en un archivo temporal que Werkzeug no cierra.
    """

    def open(self, *args, buffered=True, **kwargs):
        response = super().open(*args, buffered=buffered, **kwargs)
        body = response.request.environ.get("wsgi.input")

        if body is not None:
            body.close()

        return response


def _build_app(uploads_dir, overrides=None):
    test_app = create_app(_app_config(uploads_dir) | (overrides or {}))
    test_app.test_client_class = ClosingClient

    return test_app


def pytest_addoption(parser):
    parser.addoption(
        "--changed",
        nargs="?",
        const="main",
        metavar="RAMA",
        help="solo las pruebas de lo que cambió respecto de esa rama (main); ver tests/changes.py",
    )


def _selection(config):
    """Lo que eligió `--changed`, o `None` si no se pidió."""
    base = config.getoption("--changed")

    return select(changed_files(base)) if base else None


def pytest_report_header(config):
    chosen = _selection(config)

    if chosen is None:
        return None

    lines = [f"solo lo que cambió: {', '.join(sorted(chosen.areas)) or 'ningún área'}"]

    if chosen.shared:
        lines.append(f"compartido (lo cubre la suite completa): {', '.join(chosen.shared)}")

    return lines


def pytest_collection_modifyitems(config, items):
    """Marca cada test con su área y, si no usa la base de datos, como `unit`.

    Permite ejecutar solo una parte de la suite (`pytest -m sla`, `pytest -m unit`,
    `pytest --changed`...). Ver `tests/areas.py` y `tests/changes.py`.
    """
    for item in items:
        module = item.path.stem
        area = AREA_BY_MODULE.get(module)

        if area is None:
            raise pytest.UsageError(
                f"El módulo de tests «{module}» no pertenece a ningún área: "
                "añádelo a AREAS en tests/areas.py."
            )

        item.add_marker(getattr(pytest.mark, area))

        if "app" not in item.fixturenames:
            item.add_marker(pytest.mark.unit)

    if (chosen := _selection(config)) is not None:
        kept = [
            item
            for item in items
            if chosen.includes(item.path.stem, AREA_BY_MODULE[item.path.stem])
        ]
        config.hook.pytest_deselected(items=[item for item in items if item not in set(kept)])
        items[:] = kept


@pytest.hookimpl(tryfirst=True)
def pytest_cmdline_main(config):
    """Con `-n`, el proceso que termina le quita trabajo a otro (`--dist worksteal`): hay pruebas de
    milisegundos y pruebas de varios segundos, y con el reparto normal unos acababan mucho antes."""
    if config.getoption("numprocesses", None) and config.option.dist == "no":
        config.option.dist = "worksteal"


def _hands_out_the_tests(session) -> bool:
    """Si este es el proceso que, con `-n`, reparte los tests entre los demás (no prueba nada)."""
    return bool(session.config.getoption("numprocesses", None)) and (
        "PYTEST_XDIST_WORKER" not in os.environ and not session.config.option.collectonly
    )


def pytest_sessionstart(session):
    if _hands_out_the_tests(session):
        drop_leftovers()


def pytest_sessionfinish(session):
    if _hands_out_the_tests(session):
        drop_shared_snapshots()


@pytest.fixture(scope="session")
def _schema(tmp_path_factory):
    """El esquema de la base de pruebas: se crea una vez y se elimina al terminar."""
    app = create_app(_app_config(tmp_path_factory.mktemp("schema")))

    with app.app_context():
        create_schema()

    yield

    with app.app_context():
        drop_schema()
        db.engine.dispose()


# La aplicación que comparten los tests de un proceso y su configuración tal como nació.
#
# Medido, tres cuartas partes de un test corriente se iban en volver a crear la aplicación
# (registrar sus más de 200 rutas), a compilar cada plantilla y a traducir cada consulta: cada
# aplicación nueva empieza con esas cachés vacías. Ahora se crea una por proceso y cada test la
# recibe como recién creada: con la configuración inicial, sus propias carpetas y la base vacía.
_SHARED: dict = {}
_TEMPLATES = Path(__file__).resolve().parent.parent / ".pytest_cache" / "jinja"


def _structure(app) -> tuple:
    """Lo que un test puede añadirle a la aplicación además de su configuración: rutas,
    ganchos, manejadores de errores, filtros y comandos."""
    def sizes(groups):
        # Flask crea una entrada vacía al consultar un ámbito que no tiene nada: no cuenta.
        return tuple(sorted((str(scope), len(items)) for scope, items in groups.items() if items))

    return (
        sum(1 for _ in app.url_map.iter_rules()),
        len(app.blueprints),
        sizes(app.before_request_funcs),
        sizes(app.after_request_funcs),
        sizes(app.teardown_request_funcs),
        sizes(app.template_context_processors),
        sizes({key: sizes(codes) for key, codes in app.error_handler_spec.items()}),
        len(app.teardown_appcontext_funcs),
        len(app.jinja_env.filters),
        len(app.jinja_env.globals),
        len(app.cli.commands),
        len(app.extensions),
    )


def _shared_app(uploads_dir):
    """La aplicación compartida, como recién creada. Si el test anterior le añadió algo (una
    ruta de prueba, un gancho...), se descarta y se crea otra: ninguno hereda nada de otro."""
    if not _SHARED or _structure(_SHARED["app"]) != _SHARED["structure"]:
        app = _build_app(uploads_dir)
        # Las plantillas compiladas las comparten los procesos y las ejecuciones: Jinja comprueba
        # con una huella de su contenido que siguen siendo las mismas.
        _TEMPLATES.mkdir(parents=True, exist_ok=True)
        app.jinja_env.bytecode_cache = FileSystemBytecodeCache(str(_TEMPLATES))
        _SHARED.update(
            app=app,
            config=copy.deepcopy(dict(app.config)),
            instance_path=app.instance_path,
            structure=_structure(app),
        )

    app = _SHARED["app"]
    app.config.clear()
    app.config.update(copy.deepcopy(_SHARED["config"]) | _storage_config(uploads_dir))
    app.instance_path = _SHARED["instance_path"]
    # Flask no admite rutas nuevas después de la primera petición; para este test aún no hubo
    # ninguna.
    app._got_first_request = False

    return app


@pytest.fixture()
def app(tmp_path, _schema):
    app = _shared_app(tmp_path / "uploads")

    yield app

    with app.app_context():
        db.session.remove()
        # Cada test empieza con la base vacía (ver `tests/database.py`).
        empty_tables()

        # Cerrar el pool devuelve sus conexiones a la reserva del proceso
        # (`tests/database.py`), limpias, para el test siguiente.
        db.engine.dispose()


@pytest.fixture()
def next_app(app, tmp_path):
    """`next_app()` es la aplicación que recibiría el test siguiente."""
    return lambda: _shared_app(tmp_path / "siguiente" / "uploads")


@pytest.fixture()
def make_app(app, tmp_path):
    """Otra aplicación sobre el mismo esquema, con algunos valores distintos de los iniciales
    (`make_app(DATABASE_POOL_SIZE=1)`): para lo que se fija al crear el motor. Pide `app`,
    que deja la base vacía al terminar; aquí solo se cierra su motor."""
    built = []

    def build(**overrides):
        other = _build_app(tmp_path / f"uploads-{len(built)}", overrides)
        built.append(other)

        return other

    yield build

    for other in built:
        with other.app_context():
            db.session.remove()
            db.engine.dispose()


@pytest.fixture()
def clock(app, monkeypatch):
    """«La hora» que ven los períodos de SLA: noviembre de 2026 en Santiago, y se mueve a
    mano (`clock.set(...)`). Las pruebas de SLA llaman a las funciones con esa hora y las
    ayudas de `tests/sla_helpers.py` arman los momentos."""
    app.config["APP_TIMEZONE"] = "America/Santiago"
    fake = FakeClock()
    monkeypatch.setattr(periods, "current_time", lambda: fake.now)

    return fake


@pytest.fixture()
def client(app):
    return app.test_client()


@pytest.fixture()
def seeded_roles(app):
    """Carga los cuatro roles estructurales en la base de pruebas."""
    with app.app_context():
        seed_roles()


@pytest.fixture()
def seeded_catalogs(app):
    """Carga los catálogos iniciales de tickets en la base de pruebas. Son siempre las mismas
    filas: desde el segundo test se copian."""
    with app.app_context():
        replay("catalogs", seed_catalogs)


@pytest.fixture()
def ticket_catalog_ids(app, seeded_roles, seeded_catalogs):
    """Identificadores de catálogos listos para crear tickets.

    Incluye una ubicación de prueba, porque el seed no crea ninguna.
    """
    with app.app_context():
        location = Ubicacion(nombre="Oficina central", tipo="OFICINA")
        db.session.add(location)
        db.session.commit()

        return {
            "category_id": db.session.scalar(
                db.select(Categoria.id).where(
                    Categoria.codigo == "SIN_CLASIFICAR"
                )
            ),
            "priority_id": db.session.scalar(
                db.select(Prioridad.id).where(Prioridad.codigo == "MEDIA")
            ),
            "location_id": location.id,
        }


@pytest.fixture()
def make_user(app):
    """Crea un usuario de pruebas con el rol indicado por su código."""

    def _make_user(role_code: str, username: str | None = None, **extra):
        with app.app_context():
            role = db.session.scalar(
                db.select(Role).where(Role.codigo == role_code)
            )

            if role is None:
                role = Role(
                    codigo=role_code,
                    nombre=role_code.capitalize(),
                    descripcion="Rol para pruebas.",
                )
                db.session.add(role)
                db.session.flush()

            username = username or f"{role_code.lower()}_test"

            # `extra` puede sobrescribir cualquier valor por defecto
            # (nombre, apellido, activo...).
            values = {
                "nombre": role_code.capitalize(),
                "apellido": "Pruebas",
                "username": username,
                "email": f"{username}@ticketnode.local",
                "password_hash": _test_password_hash(),
                "rol_id": role.id,
            }
            values.update(extra)

            user = User(**values)

            db.session.add(user)
            db.session.flush()
            # Antes de confirmar: después, cada dato se volvería a leer de la base.
            made = {
                "id": user.id,
                "username": user.username,
                "password": TEST_PASSWORD,
            }
            db.session.commit()

            return made

    return _make_user


@pytest.fixture()
def admin_user(app):
    with app.app_context():
        admin_role = Role(
            codigo="ADMINISTRADOR",
            nombre="Administrador",
            descripcion="Rol administrativo para pruebas.",
        )

        db.session.add(admin_role)
        db.session.flush()

        user = User(
            nombre="Admin",
            apellido="Pruebas",
            username="admin_test",
            email="admin.test@ticketnode.local",
            password_hash=_test_password_hash(),
            rol_id=admin_role.id,
        )

        db.session.add(user)
        db.session.commit()

        return {
            "id": user.id,
            "username": user.username,
            "password": TEST_PASSWORD,
        }


@pytest.fixture()
def catalog(app, seeded_roles, seeded_catalogs):
    """Categorías, una ubicación y las prioridades ya cargadas."""
    with app.app_context():
        hardware = Categoria(nombre="Hardware", orden=1)
        networks = Categoria(nombre="Redes", orden=2)
        location = Ubicacion(nombre="Casa matriz", tipo="SUCURSAL")
        db.session.add_all([hardware, networks, location])
        db.session.commit()

        return {
            "hardware": hardware.id,
            "networks": networks.id,
            "fallback": db.session.scalar(
                db.select(Categoria.id).where(
                    Categoria.codigo == "SIN_CLASIFICAR"
                )
            ),
            "location": location.id,
            "medium": db.session.scalar(
                db.select(Prioridad.id).where(Prioridad.codigo == "MEDIA")
            ),
            "high": db.session.scalar(
                db.select(Prioridad.id).where(Prioridad.codigo == "ALTA")
            ),
        }

# --- Los 108 tickets de demostración (ver `tests/demo_data.py`) ---------------------------
#
# Cargarlos cuesta unos 6 s y muchos tests parten de ellos: se cargan una vez por ejecución (los
# demás procesos los reciben) y cada test restaura una copia exacta de la base (ver
# `tests/database.py`) y de los adjuntos que dejó la carga.


@pytest.fixture(scope="session")
def shared_dir(tmp_path_factory):
    """Una carpeta común a todos los procesos de esta ejecución, y solo de ella."""
    base = tmp_path_factory.getbasetemp()

    return base.parent if "PYTEST_XDIST_WORKER" in os.environ else base


@pytest.fixture()
def remember(app, shared_dir):
    """Deja la base como la deja `build`, que solo se ejecuta la primera vez: los demás tests
    reciben una copia exacta. `build` devuelve datos simples (números, rutas), nunca filas de la
    base; solo se recuerda la base, no lo que deje en disco."""
    def get(name, build):
        with app.app_context():
            ready_snapshot(name, shared_dir, build)

            return restore_snapshot(name)

    return get


@pytest.fixture()
def prepared(app, remember):
    """La base como la tendría quien siguió el README hasta antes del seed."""
    app.config["APP_TIMEZONE"] = "America/Santiago"
    remember("demo_prepared", lambda: prepare(app))


@pytest.fixture()
def seeded(app, shared_dir, remember):
    uploads = Path(app.config["UPLOADS_DIR"])
    kept = shared_dir / "seeded-uploads"
    app.config["APP_TIMEZONE"] = "America/Santiago"

    def load():
        remember("demo_prepared", lambda: prepare(app))
        result = seed_demo_tickets(now=NOW)
        shutil.copytree(uploads, kept, dirs_exist_ok=True)

        return result

    result = remember("demo_seeded", load)
    shutil.copytree(kept, uploads, dirs_exist_ok=True)

    return result


@pytest.fixture()
def refreshed(app, seeded, remember):
    """Los mismos 108 tickets después de volver a ejecutar el seed tres días más tarde. Devuelve
    cómo estaban antes: sus fechas (`dates`) y todo lo demás (`content`)."""
    def refresh():
        before = {"dates": date_snapshot(), "content": content_snapshot()}
        seed_demo_tickets(now=NOW + timedelta(days=3))

        return before

    return remember("demo_refreshed", refresh)
