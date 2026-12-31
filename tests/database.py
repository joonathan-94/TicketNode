"""La base de datos de la suite: su protección, su esquema y su limpieza.

**Protección crítica.** `checked_database_url` es la única puerta de entrada a la base
de pruebas: se niega a devolver una URL que no apunte a `ticketnode_test`, y todo lo que
borra o crea tablas (los fixtures de `conftest.py` y `empty_tables`) la llama antes de
tocar nada. Así ninguna operación destructiva de la suite puede alcanzar `ticketnode_dev`.
No se debe debilitar ni saltarse.

**Por qué el esquema no se recrea en cada test.** Medido sobre una muestra de 237 tests,
el 83 % del tiempo se iba en preparar y limpiar fixtures (`drop_all` + `create_all` +
`drop_all` en cada test, unos 330 ms) y solo el 17 % en los tests. Ahora:

- el esquema se crea **una vez por sesión** (una vez por proceso con `pytest-xdist`) y se
  elimina al terminar;
- entre un test y el siguiente solo se **vacían las tablas que quedaron con filas** y se
  reinician las secuencias (`empty_tables`, unos pocos milisegundos): cada test sigue
  empezando con la base vacía y con los identificadores en 1, como si fuera recién creada.

Se vacían las tablas (y no se envuelve cada test en una transacción que se deshace)
porque la aplicación y los tests dependen de confirmaciones reales: `now()` cambia entre
transacciones (el orden por fecha), y los tests con hilos usan conexiones distintas que
solo ven lo ya confirmado.

**Instantáneas.** Algunos tests parten de un estado caro de construir (por ejemplo, los 108
tickets de demostración, unos 6 s). `take_snapshot` guarda una copia de los datos en un
esquema auxiliar y `restore_snapshot` la restaura en unas decenas de milisegundos: el
estado se construye una vez por proceso y cada test parte de una copia exacta (mismas
filas y mismas secuencias). La instantánea solo cubre la base de datos: lo que un test
deja en disco (como los adjuntos) lo copia quien la usa.

Con `pytest-xdist` la construye el primer proceso que la necesita y los demás la reciben
(`ready_snapshot`): seis procesos cargando a la vez los mismos tickets tardaban unos 20 s.

**Ejecución en paralelo.** Con `pytest-xdist` cada proceso trabaja en su propio esquema de
PostgreSQL (`wd_test_gw0`, `wd_test_gw1`...) dentro de la misma base `ticketnode_test`: no
hace falta crear bases ni permisos nuevos, y la protección anterior sigue valiendo.

**Conexiones reutilizadas entre tests.** Cada test crea su aplicación y su motor de
SQLAlchemy, y antes cada uno abría conexiones nuevas: en Windows PostgreSQL crea un proceso
por conexión y cada una costaba unos 54 ms, en miles de tests. Ahora los motores reciben
sus conexiones de una reserva del proceso (`reusable_engine_options`): al cerrar el motor,
la conexión vuelve a la reserva limpia (sin transacción, con la configuración de sesión
restablecida y sin bloqueos consultivos) y el test siguiente la reutiliza. Cada test sigue
teniendo su aplicación y su motor propios; solo se ahorra abrir la conexión.
"""

import os
import pickle
import threading
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass
from functools import cache
from pathlib import Path

import psycopg
from psycopg.pq import TransactionStatus
from sqlalchemy import text
from sqlalchemy.engine import make_url

from src.ticketnode.extensions import db

TEST_DATABASE_NAME = "ticketnode_test"


def checked_database_url() -> str:
    """La URL de la base de pruebas; `RuntimeError` si no es `ticketnode_test`."""
    test_database_url = os.getenv("TEST_DATABASE_URL")

    if not test_database_url:
        raise RuntimeError(
            "Falta TEST_DATABASE_URL para ejecutar los tests."
        )

    database_name = make_url(test_database_url).database

    if database_name != TEST_DATABASE_NAME:
        raise RuntimeError(
            "Los tests solo pueden ejecutarse sobre ticketnode_test."
        )

    return test_database_url


def _drop_schema(connection, schema: str) -> None:
    """Borra un esquema de pruebas, de a un proceso por vez.

    Borrarlo bloquea cada tabla, índice y secuencia hasta el fin de la transacción; varios a la
    vez agotan la memoria de bloqueos de PostgreSQL (`max_locks_per_transaction`).
    """
    connection.execute(text("SELECT pg_advisory_xact_lock(hashtext('wd_test_drop_schema'))"))
    connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))


def worker_schema() -> str | None:
    """El esquema propio de este proceso con `pytest-xdist`, o None sin paralelismo
    (entonces se usa el esquema por defecto, como siempre)."""
    worker = os.getenv("PYTEST_XDIST_WORKER")

    return f"wd_test_{worker}" if worker else None


def engine_options() -> dict:
    """Opciones del motor de SQLAlchemy: dirige las conexiones al esquema del proceso.

    Además, confirmar no espera a que el disco termine de escribir (`synchronous_commit`): si el
    equipo se apaga a mitad de una prueba, no hay nada que conservar. Lo demás no cambia: las
    transacciones, los bloqueos y las restricciones son los de siempre. Compilar las consultas
    (`jit`) solo compensa con muchos datos.
    """
    schema = worker_schema()
    options = "-csynchronous_commit=off -cjit=off"

    if schema is not None:
        options += f" -csearch_path={schema}"

    return {"connect_args": {"options": options}}


# --- Conexiones reutilizadas -------------------------------------------------------

# Las conexiones que esperan al próximo test. Los tests con hilos devuelven conexiones
# desde otros hilos, de ahí el candado.
_IDLE: list["_ReusableConnection"] = []
_IDLE_LOCK = threading.Lock()

# Lo que deja una conexión como recién abierta: la configuración de sesión vuelve a la de
# su arranque (el `search_path` del esquema del proceso) y se sueltan los bloqueos
# consultivos de sesión. Los de transacción ya se soltaron con el `ROLLBACK`.
_RESET_SESSION = "RESET ALL; SELECT pg_advisory_unlock_all()"


class _ReusableConnection(psycopg.Connection):
    """Una conexión de psycopg que, al cerrarla, vuelve a la reserva en vez de cerrarse."""

    def close(self) -> None:
        if self.closed:
            return

        try:
            if self.info.transaction_status != TransactionStatus.IDLE:
                self.rollback()

            self.execute(_RESET_SESSION)
            self.commit()
        except psycopg.Error:
            # Rota o a medio usar: no se reutiliza.
            self.close_for_real()
            return

        with _IDLE_LOCK:
            _IDLE.append(self)

    def close_for_real(self) -> None:
        super().close()


def reusable_engine_options(database_url: str) -> dict:
    """Opciones del motor para que tome sus conexiones de la reserva del proceso.

    `database_url` debe venir de `checked_database_url`: la reserva nunca abre una
    conexión a otra base que `ticketnode_test`.
    """
    url = make_url(database_url)

    if url.database != TEST_DATABASE_NAME:
        raise RuntimeError("Las conexiones reutilizadas solo pueden apuntar a ticketnode_test.")

    conninfo = url.set(drivername="postgresql").render_as_string(hide_password=False)
    connect_kwargs = engine_options().get("connect_args", {})

    def creator():
        with _IDLE_LOCK:
            while _IDLE:
                connection = _IDLE.pop()

                if not connection.closed:
                    return connection

        return _ReusableConnection.connect(conninfo, **connect_kwargs)

    return {"creator": creator}


def close_idle_connections() -> None:
    """Cierra de verdad las conexiones en espera (al terminar la sesión)."""
    with _IDLE_LOCK:
        while _IDLE:
            _IDLE.pop().close_for_real()


def create_schema() -> None:
    """Deja un esquema nuevo y vacío. Necesita el contexto de una aplicación de pruebas
    (cuya URL ya pasó por `checked_database_url`)."""
    schema = worker_schema()

    if schema is None:
        db.drop_all()
    else:
        with db.engine.begin() as connection:
            _drop_schema(connection, schema)
            connection.execute(text(f'CREATE SCHEMA "{schema}"'))

    _create_unlogged_tables()

    with db.engine.begin() as connection:
        connection.exec_driver_sql(_empty_tables_function())


def _create_unlogged_tables() -> None:
    """`db.create_all()` con las tablas `UNLOGGED`: PostgreSQL no escribe el registro con que
    recuperaría sus filas si el equipo se apagara, que en una prueba no hace falta. Los modelos no
    cambian: el prefijo se pone solo mientras se crean."""
    tables = db.metadata.sorted_tables

    for table in tables:
        table._prefixes.append("UNLOGGED")

    try:
        db.create_all()
    finally:
        for table in tables:
            table._prefixes.remove("UNLOGGED")

    # Se compactan aquí cuando hace falta (`empty_tables`): el mantenimiento automático de
    # PostgreSQL no tiene nada que hacer en tablas que se vacían cada pocos milisegundos.
    with db.engine.begin() as connection:
        connection.exec_driver_sql(
            "; ".join(f'ALTER TABLE "{table.name}" SET (autovacuum_enabled = off)' for table in tables)
        )


def drop_schema() -> None:
    """Elimina el esquema de pruebas (y sus instantáneas) al terminar la sesión, y cierra
    las conexiones que esperaban al próximo test."""
    drop_snapshots()
    schema = worker_schema()

    if schema is None:
        db.drop_all()

        with db.engine.begin() as connection:
            connection.exec_driver_sql(f"DROP FUNCTION IF EXISTS {_EMPTY_TABLES}()")
    else:
        with db.engine.begin() as connection:
            _drop_schema(connection, schema)

    db.engine.dispose()
    close_idle_connections()


@cache
def _non_empty_tables_query(table_names: tuple[str, ...]) -> str:
    """Una sola consulta que devuelve el nombre de las tablas que tienen alguna fila."""
    return " UNION ALL ".join(
        f"SELECT '{name}' AS name WHERE EXISTS (SELECT 1 FROM \"{name}\")"
        for name in table_names
    )


_EMPTY_TABLES = "wd_test_empty_tables"

# Desde qué tamaño se compacta una tabla ya vacía. Borrar filas no encoge una tabla: medido, tras
# 120 cargas de los tickets de demostración el historial ocupaba 33 MB, y cada consulta que lo
# recorría tardaba más cuanto más avanzaba la suite (un test de 0,5 s llegaba a tardar 16 s).
_BLOATED_BYTES = 4 * 1024 * 1024


def _empty_tables_function() -> str:
    """La función de PostgreSQL que vacía las tablas con filas, de las que dependen hacia las que
    no, y devuelve todas las secuencias a 1 (los ids de un test no dependen de los anteriores).
    Devuelve los nombres de las tablas que crecieron demasiado.

    Vive en la base porque se ejecuta entre test y test: es un solo viaje en vez de uno por tabla,
    y PostgreSQL recuerda cómo ejecutar cada paso.
    """
    deletes = "\n".join(
        f'IF EXISTS (SELECT 1 FROM "{table.name}") THEN DELETE FROM "{table.name}"; '
        f"IF pg_relation_size('\"{table.name}\"') > {_BLOATED_BYTES} "
        f"THEN bloated := bloated || '{table.name}'::text; END IF; END IF;"
        for table in reversed(db.metadata.sorted_tables)
    )

    return f"""
        CREATE OR REPLACE FUNCTION {_EMPTY_TABLES}() RETURNS text[] LANGUAGE plpgsql AS $$
        DECLARE bloated text[] := ARRAY[]::text[];
        BEGIN
            {deletes}
            PERFORM setval(c.oid::regclass, 1, false) FROM pg_class c
            WHERE c.relkind = 'S' AND c.relnamespace = current_schema()::regnamespace;
            RETURN bloated;
        END $$
    """


def empty_tables() -> None:
    """Deja la base como recién creada: sin filas y con las secuencias en 1.

    Borra solo las tablas que tienen filas, de las que dependen hacia las que no, y lo
    hace con `DELETE` (no `TRUNCATE`, que en esta base cuesta más que recrear el
    esquema). Necesita el contexto de una aplicación de pruebas y que no haya una
    sesión abierta con cambios sin confirmar (`db.session.remove()` antes).
    """
    with db.engine.begin() as connection:
        bloated = connection.exec_driver_sql(f"SELECT {_EMPTY_TABLES}()").scalar_one()

    if bloated:
        # Fuera de una transacción, como lo exige `VACUUM`. Con la tabla vacía es casi inmediato.
        with db.engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
            connection.exec_driver_sql("VACUUM " + ", ".join(f'"{name}"' for name in bloated))


# --- Instantáneas -------------------------------------------------------------------


@dataclass(frozen=True)
class _Snapshot:
    schema: str
    # Las tablas que tenían filas, y las secuencias usadas con su último valor.
    tables: frozenset[str]
    sequences: tuple[tuple[str, int, bool], ...]
    extra: object


_SNAPSHOTS: dict[str, _Snapshot] = {}


def _snapshot_schema(name: str) -> str:
    return f"{worker_schema() or 'wd_test'}_snap_{name}"


def _written_columns(table) -> str:
    """Las columnas que se escriben: las que calcula la base de datos no admiten un valor."""
    return ", ".join(f'"{column.name}"' for column in table.columns if column.computed is None)


def has_snapshot(name: str) -> bool:
    return name in _SNAPSHOTS


# Las instantáneas que comparten los procesos de una ejecución.
_SHARED_PREFIX = "wd_test_shared_"


def ready_snapshot(name: str, directory: Path, build: Callable[[], object]) -> None:
    """Deja lista la instantánea `name`. La construye el primer proceso que la necesita, con
    `build` (que deja los datos en la base y devuelve el `extra`), y los demás esperan y la
    reciben: `directory` es una carpeta común a todos los procesos de esta ejecución."""
    if has_snapshot(name):
        return

    record = directory / f"snapshot-{name}.pickle"

    with _one_process_at_a_time(name):
        if record.exists():
            _SNAPSHOTS[name] = pickle.loads(record.read_bytes())
            return

        extra = build()
        shared = worker_schema() is not None
        take_snapshot(name, extra, schema=f"{_SHARED_PREFIX}{name}" if shared else None)
        record.write_bytes(pickle.dumps(_SNAPSHOTS[name]))


@contextmanager
def _one_process_at_a_time(name: str):
    """Un bloqueo de PostgreSQL común a los procesos. Es de la conexión: si el proceso muere, se
    suelta solo."""
    conninfo = make_url(checked_database_url()).set(drivername="postgresql")

    with psycopg.connect(conninfo.render_as_string(hide_password=False)) as connection:
        connection.execute("SELECT pg_advisory_lock(hashtext(%s))", (f"{_SHARED_PREFIX}{name}",))
        yield


def drop_shared_snapshots() -> None:
    """Elimina las instantáneas compartidas, cuando ya terminaron todos los procesos."""
    _drop_schemas(_SHARED_PREFIX)


def drop_leftovers() -> None:
    """Elimina los esquemas que dejó una ejecución en paralelo que se interrumpió: nadie más los
    borraría, y ralentizan todo lo que recorre la base entera (como su tamaño, que consulta
    «Estado del sistema»). Se llama al empezar, antes de que los procesos creen los suyos."""
    _drop_schemas("wd_test_")


def _drop_schemas(prefix: str) -> None:
    conninfo = make_url(checked_database_url()).set(drivername="postgresql")

    # Cada uno en su transacción: borrar cientos de tablas en una sola agotaría los bloqueos.
    with psycopg.connect(
        conninfo.render_as_string(hide_password=False), autocommit=True
    ) as connection:
        schemas = connection.execute(
            "SELECT nspname FROM pg_namespace WHERE starts_with(nspname, %s)", (prefix,)
        ).fetchall()

        for (schema,) in schemas:
            connection.execute(f'DROP SCHEMA "{schema}" CASCADE')


def take_snapshot(
    name: str, extra: object = None, *, schema: str | None = None, only: set[str] | None = None
) -> None:
    """Guarda una copia de los datos de todas las tablas (o solo de `only`) con el nombre `name`.

    `extra` es un valor cualquiera que `restore_snapshot` devuelve (por ejemplo, el
    resultado de la carga que produjo los datos). No debe haber cambios sin confirmar.
    """
    schema = schema or _snapshot_schema(name)
    tables = db.metadata.sorted_tables
    query = _non_empty_tables_query(tuple(table.name for table in tables))
    db.session.remove()

    with db.engine.begin() as connection:
        connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        non_empty = set(connection.execute(text(query)).scalars())

        if only is not None:
            non_empty &= only

        for table in tables:
            if table.name in non_empty:
                connection.execute(
                    text(
                        f'CREATE UNLOGGED TABLE "{schema}"."{table.name}" AS '
                        f'SELECT {_written_columns(table)} FROM "{table.name}"'
                    )
                )

        # Cada una con la tabla de su columna (la del número público no tiene).
        owners = connection.execute(
            text(
                "SELECT c.relname, t.relname FROM pg_class c "
                "LEFT JOIN pg_depend d ON d.objid = c.oid AND d.classid = 'pg_class'::regclass "
                "AND d.refclassid = 'pg_class'::regclass AND d.deptype IN ('a', 'i') "
                "LEFT JOIN pg_class t ON t.oid = d.refobjid "
                "WHERE c.relkind = 'S' AND c.relnamespace = current_schema()::regnamespace"
            )
        ).all()
        sequence_names = [
            sequence for sequence, table in owners if only is None or table in non_empty
        ]
        sequences = []

        for sequence in sequence_names:
            last_value, is_called = connection.execute(
                text(f'SELECT last_value, is_called FROM "{sequence}"')
            ).one()

            if is_called:
                sequences.append((sequence, last_value, is_called))

    _SNAPSHOTS[name] = _Snapshot(
        schema=schema,
        tables=frozenset(non_empty),
        sequences=tuple(sequences),
        extra=extra,
    )


def restore_snapshot(name: str) -> object:
    """Deja la base exactamente como estaba al tomar la instantánea `name` (filas y
    secuencias) y devuelve su `extra`. Descarta cualquier cambio posterior."""
    snapshot = _SNAPSHOTS[name]
    db.session.remove()

    with db.engine.begin() as connection:
        # Todo en un solo viaje.
        connection.exec_driver_sql(f"SELECT {_EMPTY_TABLES}(); {_copy_statements(snapshot)}")

    return snapshot.extra


def _copy_statements(snapshot: _Snapshot) -> str:
    """Las sentencias que copian las filas y las secuencias de una instantánea."""
    statements = []

    for table in db.metadata.sorted_tables:
        if table.name in snapshot.tables:
            columns = _written_columns(table)
            statements.append(
                f'INSERT INTO "{table.name}" ({columns}) '
                f'SELECT {columns} FROM "{snapshot.schema}"."{table.name}"'
            )

    statements += [
        f"SELECT setval('\"{sequence}\"'::regclass, {int(last)}, {bool(called)})"
        for sequence, last, called in snapshot.sequences
    ]

    return "; ".join(statements)


def replay(name: str, build: Callable[[], object]) -> None:
    """Agrega a la base las filas que agrega `build`, que solo se ejecuta la primera vez.

    A diferencia de `restore_snapshot`, no toca lo que ya haya en las demás tablas. Es para una
    carga que siempre da las mismas filas y no depende de nada más, como los catálogos iniciales;
    si alguna de sus tablas ya tiene filas, se ejecuta `build` de verdad.
    """
    snapshot = _SNAPSHOTS.get(name)
    db.session.remove()

    if snapshot is None:
        before = _tables_with_rows()
        build()
        added = _tables_with_rows() - before
        take_snapshot(name, only=added)
        return

    with db.engine.begin() as connection:
        occupied = connection.exec_driver_sql(
            _non_empty_tables_query(tuple(sorted(snapshot.tables)))
        ).first()

        if occupied is None:
            connection.exec_driver_sql(_copy_statements(snapshot))
            return

    build()


def _tables_with_rows() -> set[str]:
    with db.engine.connect() as connection:
        names = tuple(table.name for table in db.metadata.sorted_tables)

        return set(connection.exec_driver_sql(_non_empty_tables_query(names)).scalars())


def drop_snapshot(name: str) -> None:
    """Elimina la instantánea `name` (si existe)."""
    snapshot = _SNAPSHOTS.pop(name, None)

    # Las compartidas pueden hacerles falta a otros procesos (`drop_shared_snapshots`).
    if snapshot is not None and not snapshot.schema.startswith(_SHARED_PREFIX):
        with db.engine.begin() as connection:
            connection.execute(text(f'DROP SCHEMA IF EXISTS "{snapshot.schema}" CASCADE'))


def drop_snapshots() -> None:
    """Elimina todas las instantáneas de este proceso."""
    for name in list(_SNAPSHOTS):
        drop_snapshot(name)
