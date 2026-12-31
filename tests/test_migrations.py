"""Las migraciones de Alembic (docs/10, «Base de datos»; docs/16, «Actualizar una instalación existente»).

El resto de la suite crea el esquema con `db.create_all()` a partir de los modelos, así que
ninguna otra prueba comprueba que las migraciones den ese mismo esquema. Estas lo hacen con
el procedimiento de siempre (`flask db ...`), en un esquema propio y desechable dentro de
`ticketnode_test`:

1. **Las migraciones son coherentes.** Suben todas y hay **una sola cabeza** (dos ramas de
   migraciones que se cruzan son un clásico); `db check` no encuentra diferencias con los
   modelos (una migración olvidada, o escrita a mano con algo distinto de lo que dicen los
   modelos, hace fallar este test); bajan hasta la base y **no queda nada** (todas las
   `downgrade` se ejecutan sin error y dejan la base vacía, también la de la secuencia de los
   tickets; no detecta una `downgrade` que olvide deshacer un detalle que otra migración
   anterior ya borra después); y vuelven a subir y siguen coincidiendo con los modelos.
2. **Las migraciones y los modelos crean exactamente lo mismo.** Se levanta un esquema
   con las migraciones y otro con los modelos y se comparan sus columnas, restricciones
   (también los `CHECK`), índices y secuencias, leídos del catálogo de PostgreSQL.
3. **Una instalación limpia funciona.** `db check` compara tablas, columnas e índices, pero
   no ve las secuencias ni las restricciones `CHECK` ni los valores por defecto del servidor:
   si una migración se olvidara de la secuencia de los tickets, `db check` pasaría y nadie
   podría crear un ticket. Esta prueba sigue el README como lo haría quien clona el
   repositorio (migraciones, datos iniciales, equipo y tickets de demostración, avisos y
   planificador) sobre un esquema creado **solo por las migraciones**, y comprueba lo que
   deja en la base de datos.

Corren en otro proceso porque el `env.py` de Alembic reconfigura el logging de todo el
proceso (`fileConfig`) y eso desactivaría los registros de los demás tests. Ese proceso
apunta, con una variable de entorno, al esquema de cada test: nunca a `ticketnode_dev`.
"""

import itertools
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from src.ticketnode.extensions import db
from src.ticketnode.seeds.demo_tickets_data import DEMO_TICKETS
from tests.database import checked_database_url, worker_schema
from tests.demo_data import DEMO_PASSWORD

ROOT = Path(__file__).resolve().parent.parent

# Tablas y secuencia que tienen que existir al subir (una muestra de cada fase).
EXPECTED_TABLES = {
    "usuarios",
    "auditoria_administrativa",
    "tickets",
    "transiciones_estados",
    "comentarios",
    "archivos",
    "calendarios_laborales",
    "politicas_sla",
    "tickets_sla_periodos",
    "notificaciones",
}

# La salida de `run-scheduler --once`.
SCHEDULER_LINE = re.compile(
    r"SLA próximo a vencer: (?P<warnings>\d+)\. SLA vencido: (?P<breaches>\d+)\. "
    r"Tickets cerrados automáticamente: (?P<closed>\d+)\. Errores: (?P<failures>\d+)\."
)


@contextmanager
def _scratch_schema(suffix, **extra_env):
    """Un esquema vacío y desechable dentro de `ticketnode_test`, y los comandos de Flask que
    apuntan a él. Se elimina al terminar, pase lo que pase."""
    base_url = checked_database_url()
    schema = f"{worker_schema() or 'wd_test'}_{suffix}"
    # Lo que el subproceso escribe en disco (adjuntos, respaldos, logs y el latido del
    # planificador) va a una carpeta temporal, nunca a `instance/`.
    scratch = Path(tempfile.mkdtemp(prefix="wd-migraciones-"))
    engine = create_engine(base_url)
    url = make_url(base_url).update_query_dict({"options": f"-csearch_path={schema}"})
    env = {
        **os.environ,
        "DATABASE_URL": url.render_as_string(hide_password=False),
        "SCRATCH_SCHEMA": schema,
        "SECRET_KEY": "migrations-test",
        "LOG_LEVEL": "ERROR",
        # Por una tubería, Windows codifica la salida en cp1252: sin esto las tildes de lo
        # que imprimen los comandos no se leerían como UTF-8.
        "PYTHONUTF8": "1",
        "UPLOADS_DIR": str(scratch / "uploads"),
        "BACKUPS_DIR": str(scratch / "backups"),
        "LOG_DIR": str(scratch / "logs"),
        "SCHEDULER_HEARTBEAT_FILE": str(scratch / "scheduler-heartbeat.json"),
        **extra_env,
    }
    flask = _Commands(env)

    try:
        with engine.begin() as connection:
            connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
            connection.execute(text(f'CREATE SCHEMA "{schema}"'))

        yield engine, schema, flask
    finally:
        flask.close()

        with engine.begin() as connection:
            connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))

        engine.dispose()
        shutil.rmtree(scratch, ignore_errors=True)


# Un proceso de Flask que ejecuta los comandos que recibe por su entrada, uno por línea, y responde
# con una línea que empieza por `@@@`. Se niega a empezar si no está en el esquema desechable de
# `ticketnode_test`: un descuido aquí tocaría otra base.
COMMAND_LOOP = """
import json, os, sys
sys.path.insert(0, ".")
from sqlalchemy import text
from src.ticketnode import create_app
from src.ticketnode.extensions import db

app = create_app()

with app.app_context():
    where = tuple(db.session.execute(text("SELECT current_database(), current_schema()")).one())

assert where == ("ticketnode_test", os.environ["SCRATCH_SCHEMA"]), where

runner = app.test_cli_runner()

for line in sys.stdin:
    result = runner.invoke(args=json.loads(line))
    error = "" if result.exception is None else repr(result.exception)
    print("\\n@@@" + json.dumps([result.exit_code, result.output + error]), flush=True)
"""


class _Commands:
    """`flask("db", "upgrade")` ejecuta el comando y devuelve lo que escribió; el test falla con
    eso mismo si terminó con error.

    Todos van a un mismo proceso, que arranca con el primero: arrancar Python y la aplicación para
    cada comando costaba más que el propio comando."""

    def __init__(self, env):
        self.env = env
        self.process = None

    def __call__(self, *args):
        if self.process is None:
            self.process = subprocess.Popen(
                [sys.executable, "-c", COMMAND_LOOP],
                cwd=ROOT,
                env=self.env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
            )

        self.process.stdin.write(json.dumps(args) + "\n")
        self.process.stdin.flush()
        # Alembic escribe directamente en la salida del proceso, antes de la respuesta.
        lines = []

        for line in self.process.stdout:
            if line.startswith("@@@"):
                break

            lines.append(line)
        else:
            raise AssertionError(f"{' '.join(args)}: el proceso terminó:\n{''.join(lines)[-2000:]}")

        code, output = json.loads(line[3:])
        output = "".join(lines).strip() + output

        assert code == 0, f"{' '.join(args)} falló:\n{output[-2000:]}"

        return output

    def close(self):
        if self.process is not None:
            self.process.kill()
            self.process.communicate()


def _scalar(engine, schema, sql):
    """Una consulta sobre el esquema desechable."""
    with engine.connect() as connection:
        connection.execute(text(f'SET search_path TO "{schema}"'))

        return connection.scalar(text(sql))


def _scheduler_counts(output):
    """Lo que informó `run-scheduler --once`, como números."""
    found = SCHEDULER_LINE.search(output)

    assert found is not None, f"no se reconoce la salida del planificador:\n{output}"

    return {name: int(value) for name, value in found.groupdict().items()}


def test_the_migrations_apply_match_the_models_and_revert():
    with _scratch_schema("migrations") as (engine, schema, flask):

        def objects():
            with engine.connect() as connection:
                tables = set(
                    connection.scalars(
                        text(
                            "SELECT table_name FROM information_schema.tables "
                            "WHERE table_schema = :schema"
                        ),
                        {"schema": schema},
                    )
                )
                sequences = set(
                    connection.scalars(
                        text(
                            "SELECT sequence_name FROM information_schema.sequences "
                            "WHERE sequence_schema = :schema"
                        ),
                        {"schema": schema},
                    )
                )

            return tables, sequences

        # 1. Suben, hay una sola cabeza y dan lo mismo que los modelos.
        flask("db", "upgrade")
        flask("db", "check")
        heads = flask("db", "heads").split("\n")
        current = flask("db", "current")

        assert len(heads) == 1, f"hay más de una cabeza de migraciones: {heads}"
        assert heads[0].split()[0] in current
        assert "(head)" in current

        tables, sequences = objects()

        assert EXPECTED_TABLES <= tables
        assert "tickets_public_id_seq" in sequences

        # 2. Bajan hasta la base sin dejar nada.
        flask("db", "downgrade", "base")
        tables, sequences = objects()

        assert tables == {"alembic_version"}, f"quedaron tablas: {tables}"
        assert not sequences, f"quedaron secuencias: {sequences}"

        # Que vuelven a subir lo comprueba, una por una, la prueba que las recorre.


# Lo que define un esquema, leído del catálogo (sin la tabla de versiones de Alembic).
SCHEMA_QUERIES = {
    "columnas": """
        SELECT table_name || '.' || column_name,
               concat_ws(' | ', udt_name, character_maximum_length, is_nullable,
                         column_default, generation_expression, identity_generation)
        FROM information_schema.columns
        WHERE table_schema = :schema AND table_name <> 'alembic_version'""",
    # `contype = 'n'` son los NOT NULL, que ya se comparan como columnas.
    "restricciones": """
        SELECT c.relname || ' :: ' || k.conname, pg_get_constraintdef(k.oid)
        FROM pg_constraint k JOIN pg_class c ON c.oid = k.conrelid
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = :schema AND c.relname <> 'alembic_version'
          AND k.contype <> 'n'""",
    "índices": """
        SELECT indexname, indexdef FROM pg_indexes
        WHERE schemaname = :schema AND tablename <> 'alembic_version'""",
    "secuencias": """
        SELECT sequence_name, concat_ws(' | ', data_type, start_value, increment)
        FROM information_schema.sequences WHERE sequence_schema = :schema""",
}


def _describe_schema(engine, schema):
    with engine.connect() as connection:
        connection.execute(text(f'SET search_path TO "{schema}"'))

        return {
            kind: {
                (name.replace(f"{schema}.", ""), str(value).replace(f"{schema}.", ""))
                for name, value in connection.execute(text(query), {"schema": schema})
            }
            for kind, query in SCHEMA_QUERIES.items()
        }


def test_the_migrations_build_exactly_the_schema_of_the_models():
    with (
        _scratch_schema("from_migrations") as (engine, migrated, flask),
        _scratch_schema("from_models") as (_, modeled, _flask),
    ):
        flask("db", "upgrade")
        models_engine = create_engine(
            checked_database_url(),
            connect_args={"options": f"-csearch_path={modeled}"},
        )

        try:
            db.metadata.create_all(models_engine)
        finally:
            models_engine.dispose()

        from_migrations = _describe_schema(engine, migrated)
        from_models = _describe_schema(engine, modeled)

    for kind in SCHEMA_QUERIES:
        assert from_models[kind] or kind == "secuencias", f"no se leyó nada de {kind}"
        assert (
            sorted(from_migrations[kind] - from_models[kind]),
            sorted(from_models[kind] - from_migrations[kind]),
        ) == ([], []), f"{kind}: (solo en las migraciones, solo en los modelos)"

    assert from_models["secuencias"], "la secuencia de los tickets debe estar"


def test_a_fresh_install_built_only_from_the_migrations_works(tmp_path):
    """Los pasos del README, sobre un esquema que solo conoce las migraciones.

    `create-admin` queda fuera: pide la contraseña con `getpass`, que en Windows lee la
    consola y no una tubería (lo cubre `test_cli.py`). El equipo de `seed-demo` ya inserta
    usuarios sobre este mismo esquema.
    """
    uploads = tmp_path / "uploads"

    with _scratch_schema(
        "install", UPLOADS_DIR=str(uploads), TICKETNODE_DEMO_PASSWORD=DEMO_PASSWORD
    ) as (engine, schema, flask):

        def scalar(sql):
            return _scalar(engine, schema, sql)

        flask("db", "upgrade")

        assert "Roles creados: 4" in flask("seed-roles")

        catalogs = flask("seed-catalogs")

        assert "Estados: 6" in catalogs
        assert "prioridades: 4" in catalogs
        assert "políticas de SLA: 4" in catalogs
        assert "tipos de relación: 2" in catalogs

        demo = flask("seed-demo")

        assert "Usuarios demo creados: 12" in demo
        assert "Grupos demo creados: 3" in demo

        # Sin categorías ni ubicaciones hechas a mano (como recién instalado) el comando
        # crea las de la demostración (cuatro categorías y dos ubicaciones) y las usa.
        tickets = flask("seed-demo-tickets")

        assert f"Tickets demo creados: {len(DEMO_TICKETS)}" in tickets
        assert "Categorías y ubicaciones creadas: 6." in tickets
        assert "Aviso" not in tickets
        assert scalar("SELECT count(*) FROM categorias WHERE codigo IS NULL") == 4
        assert scalar("SELECT count(*) FROM ubicaciones") == 2

        notifications = flask("seed-demo-notifications")

        assert re.search(r"Notificaciones demo creadas: [1-9]\d*\.", notifications)

        # Los equipos y los proyectos encuentran los tickets que ya están y se unen a ellos.
        assert "Aviso" not in flask("seed-demo-assets")

        projects = flask("seed-demo-projects")

        assert "Proyectos demo creados: 5" in projects
        assert "Aviso" not in projects
        assert scalar("SELECT count(*) FROM tareas_tickets") > 0
        assert "Ausencias demo creadas: 5." in flask("seed-demo-absences")

        # Lo que quedó en la base de datos: la secuencia de los tickets, los períodos de
        # SLA y las restricciones de las migraciones aguantaron la carga completa.
        assert scalar("SELECT count(*) FROM tickets") == len(DEMO_TICKETS)
        assert scalar(
            "SELECT count(*) FROM tickets t WHERE NOT EXISTS "
            "(SELECT 1 FROM tickets_sla_periodos p WHERE p.ticket_id = t.id)"
        ) == 0, "hay tickets sin ningún período de SLA"

        status = flask("sla-status", "1")

        assert "Ticket #1" in status
        assert "SLA:" in status

        # Primera pasada del planificador sobre la base recién cargada: los períodos no
        # tienen marcas, así que avisa de lo vencido y no falla en nada.
        first = _scheduler_counts(flask("run-scheduler", "--once"))

        assert first["failures"] == 0
        assert first["breaches"] > 0, (
            "la demostración tiene tickets vencidos y el planificador no avisó de ninguno"
        )

        # RN-91: cada vencimiento avisado quedó registrado en el historial, una sola vez,
        # y avisó a alguien.
        assert scalar(
            "SELECT count(*) FROM historial_ticket WHERE tipo_evento = 'SLA_VENCIDO'"
        ) == first["breaches"]
        assert scalar(
            "SELECT count(*) FROM notificaciones WHERE tipo_evento = 'SLA_VENCIDO'"
        ) >= first["breaches"]

        # Repetirlo no falla ni duplica nada: ningún período tiene dos registros de
        # vencimiento.
        second = _scheduler_counts(flask("run-scheduler", "--once"))

        assert second["failures"] == 0
        assert scalar(
            "SELECT count(*) FROM (SELECT contexto->>'periodo_id' FROM historial_ticket "
            "WHERE tipo_evento = 'SLA_VENCIDO' GROUP BY 1 HAVING count(*) > 1) repetidos"
        ) == 0


# La migración que cambió el color de estados y prioridades por un tono, y la anterior.
TONE_MIGRATION = "b6f2c8d41e57"
BEFORE_TONES = "a3d7e91c4b20"


def test_the_tone_migration_keeps_the_colours_people_saw_and_can_be_undone():
    """Una base con los hexadecimales de siempre recibe, para cada estado y prioridad, el
    tono que ya se veía (salvo «Nuevo», que pasa a azul grisáceo), y al bajar recupera un
    hexadecimal por tono. Una prioridad sin código queda gris."""
    states = [
        ("NUEVO", "#64748B", 1),
        ("ASIGNADO", "#7C3AED", 2),
        ("EN_PROGRESO", "#1D4ED8", 3),
        ("EN_ESPERA", "#F59E0B", 4),
        ("RESUELTO", "#16A34A", 5),
        ("CERRADO", "#94A3B8", 6),
    ]
    priorities = [("BAJA", 1), ("MEDIA", 2), ("ALTA", 3), ("CRITICA", 4), (None, 5)]

    with _scratch_schema("tones") as (engine, schema, flask):
        flask("db", "upgrade", BEFORE_TONES)

        with engine.begin() as connection:
            connection.execute(text(f'SET search_path TO "{schema}"'))

            for code, color, order in states:
                connection.execute(
                    text("INSERT INTO estados (codigo, nombre_visible, color, orden) VALUES (:c, :c, :color, :o)"),
                    {"c": code, "color": color, "o": order},
                )

            for code, level in priorities:
                connection.execute(
                    text("INSERT INTO prioridades (codigo, nombre, nivel, color) VALUES (:c, :n, :l, '#123456')"),
                    {"c": code, "n": code or "Sin código", "l": level},
                )

        flask("db", "upgrade")

        def rows(table, column):
            with engine.connect() as connection:
                connection.execute(text(f'SET search_path TO "{schema}"'))

                return dict(connection.execute(text(f"SELECT codigo, {column} FROM {table}")).all())

        assert rows("estados", "tono") == {
            "NUEVO": "slate",
            "ASIGNADO": "purple",
            "EN_PROGRESO": "blue",
            "EN_ESPERA": "amber",
            "RESUELTO": "green",
            "CERRADO": "gray",
        }
        assert rows("prioridades", "tono") == {
            "BAJA": "gray",
            "MEDIA": "blue",
            "ALTA": "orange",
            "CRITICA": "red",
            None: "gray",
        }

        flask("db", "downgrade", BEFORE_TONES)

        assert rows("estados", "color")["NUEVO"] == "#64748B"
        assert rows("estados", "color")["CERRADO"] == "#94A3B8"
        assert rows("prioridades", "color")["ALTA"] == "#EA580C"
        assert _scalar(
            engine,
            schema,
            "SELECT count(*) FROM information_schema.columns "
            f"WHERE table_schema = '{schema}' AND column_name = 'tono'",
        ) == 0


def test_each_migration_can_be_undone_and_redone_on_its_own():
    """Subir hasta el final y bajar hasta el principio (el primer test) no detecta una
    `downgrade` que olvide deshacer algo que una migración anterior borra después: la
    siguiente subida chocaría con lo que quedó. Aquí cada migración se sube, se baja y se
    vuelve a subir, una por una, en una base vacía."""
    scripts = ScriptDirectory(str(ROOT / "migrations"))
    revisions = [script.revision for script in scripts.walk_revisions()][::-1]

    assert len(revisions) == len(list((ROOT / "migrations" / "versions").glob("*.py")))

    with _scratch_schema("walk") as (_engine, _schema, flask):
        for previous, revision in itertools.pairwise(["base", *revisions]):
            flask("db", "upgrade", revision)
            flask("db", "downgrade", previous)
            flask("db", "upgrade", revision)

        flask("db", "check")


# Las dos migraciones de v0.5.0 que reescriben filas que ya existían (períodos de SLA).
BEFORE_SLA_MARKS = "40eea073ad31"
AFTER_SLA_MARKS = "8938da73a2c7"


def test_the_sla_migrations_fill_in_the_periods_that_already_existed():
    """Una base con períodos de SLA anteriores a los avisos recibe el umbral de su política
    y la marca de «ya avisado» solo en lo que estaba en marcha y ya vencido: sin esto, la
    primera pasada del planificador avisaría de golpe de todo lo atrasado."""
    with _scratch_schema("slamarks") as (engine, schema, flask):
        flask("db", "upgrade", BEFORE_SLA_MARKS)

        with engine.begin() as connection:
            connection.execute(text(f'SET search_path TO "{schema}"'))
            run = connection.execute
            run(text("INSERT INTO roles (codigo, nombre) VALUES ('SOLICITANTE', 'Solicitante')"))
            run(text(
                "INSERT INTO usuarios (nombre, apellido, username, email, password_hash, rol_id) "
                "SELECT 'Ana', 'Prueba', 'ana', 'ana@ticketnode.local', 'x', id FROM roles"
            ))
            run(text("INSERT INTO estados (codigo, nombre_visible, orden) VALUES ('NUEVO', 'Nuevo', 1)"))
            run(text("INSERT INTO prioridades (nombre, nivel) VALUES ('Media', 2)"))
            run(text("INSERT INTO categorias (nombre) VALUES ('Redes')"))
            run(text(
                "INSERT INTO politicas_sla (prioridad_id, tiempo_objetivo_resolucion_minutos, "
                "umbral_aviso_consumo_porcentaje) SELECT id, 720, 75 FROM prioridades"
            ))

            for number in (1, 2, 3):
                run(text(
                    "INSERT INTO tickets (public_id, titulo, descripcion, creado_por_usuario_id, "
                    "categoria_id, prioridad_id, estado_id) "
                    "SELECT CAST(:n AS varchar), 'Ticket ' || CAST(:n AS varchar), 'x', u.id, c.id, p.id, e.id "
                    "FROM usuarios u, categorias c, prioridades p, estados e"
                ), {"n": str(number)})

            def period(ticket, *, ends, due, policy=True):
                run(text(
                    "INSERT INTO tickets_sla_periodos (ticket_id, politica_sla_id, prioridad_id, "
                    "tiempo_objetivo_resolucion_minutos, pausa_en_espera, fecha_inicio, fecha_fin, "
                    "fecha_vencimiento_resolucion) "
                    "SELECT t.id, CASE WHEN :policy THEN (SELECT id FROM politicas_sla) END, "
                    "t.prioridad_id, 720, true, now() - interval '10 days', "
                    "CASE WHEN :ends THEN now() - interval '5 days' END, "
                    "CASE WHEN :due = 'past' THEN now() - interval '1 day' "
                    "WHEN :due = 'future' THEN now() + interval '1 day' END "
                    "FROM tickets t WHERE t.titulo = :title"
                ), {"title": f"Ticket {ticket}", "ends": ends, "due": due, "policy": policy})

            period(1, ends=False, due="past")  # en marcha y vencido
            period(2, ends=True, due="past")  # ya cerrado: no se toca
            period(2, ends=False, due="future", policy=False)  # en marcha, sin política
            period(3, ends=False, due="none")  # en pausa: sin vencimiento

        flask("db", "upgrade", AFTER_SLA_MARKS)

        with engine.connect() as connection:
            connection.execute(text(f'SET search_path TO "{schema}"'))
            rows = connection.execute(text(
                "SELECT t.titulo, p.fecha_fin IS NOT NULL, p.umbral_aviso_porcentaje, "
                "p.fecha_aviso_vencimiento_enviado IS NOT NULL, p.fecha_aviso_umbral_enviado IS NOT NULL "
                "FROM tickets_sla_periodos p JOIN tickets t ON t.id = p.ticket_id "
                "ORDER BY p.id"
            )).all()

        assert rows == [
            ("Ticket 1", False, 75, True, False),  # copia el umbral y no se avisará de nuevo
            ("Ticket 2", True, 75, False, False),  # cerrado: copia el umbral, sin marca
            ("Ticket 2", False, None, False, False),  # sin política: sin umbral
            ("Ticket 3", False, 75, False, False),  # en pausa: sin marca
        ]

        flask("db", "downgrade", BEFORE_SLA_MARKS)

        assert _scalar(engine, schema, "SELECT count(*) FROM tickets_sla_periodos") == 4
        assert _scalar(
            engine,
            schema,
            "SELECT count(*) FROM information_schema.columns "
            f"WHERE table_schema = '{schema}' AND column_name IN "
            "('umbral_aviso_porcentaje', 'fecha_aviso_vencimiento_enviado')",
        ) == 0


BEFORE_DEPENDENCIES = "f4b1d7e93c58"
AFTER_DEPENDENCIES = "a4c8e1f7b253"


def test_the_dependencies_migration_takes_the_dates_of_the_subtasks():
    """Las fechas de una tarea con subtareas pasan a salir de ellas (docs/06, RN-202): las que ya
    existían quedan como las calcularía la aplicación, de adentro hacia afuera."""
    # id, tarea madre, nivel, inicio, término, estado (1 por hacer, 2 cancelada).
    tasks = [
        (1, None, 1, 1, 30, 1),
        (2, 1, 2, 2, 28, 1),
        (3, 2, 3, 9, 12, 1),
        (4, 2, 3, 10, 20, 1),
        (5, 2, 3, 1, 29, 2),  # cancelada: no cuenta
        (6, 1, 2, None, 5, 1),  # un hito, antes que todo lo demás
        (7, None, 1, 3, 4, 1),  # con una subtarea sin fechas: conserva las suyas
        (8, 7, 2, None, None, 1),
        (9, None, 1, 6, 7, 1),  # sin subtareas
        (10, None, 1, 6, 7, 1),  # sus subtareas solo tienen inicio
        (11, 10, 2, 8, None, 1),
    ]

    with _scratch_schema("dependencies") as (engine, schema, flask):
        flask("db", "upgrade", BEFORE_DEPENDENCIES)

        with engine.begin() as connection:
            connection.execute(text(f'SET search_path TO "{schema}"'))
            run = connection.execute
            run(text("INSERT INTO roles (codigo, nombre) VALUES ('TECNICO', 'Técnico')"))
            run(text(
                "INSERT INTO usuarios (nombre, apellido, username, email, password_hash, rol_id) "
                "SELECT 'Ana', 'Prueba', 'ana', 'ana@ticketnode.local', 'x', id FROM roles"
            ))
            run(text(
                "INSERT INTO proyectos (nombre, metodologia, usuario_creacion_id) "
                "SELECT 'Red', 'CLASICO', id FROM usuarios"
            ))
            run(text(
                "INSERT INTO estados_tarea_proyecto (proyecto_id, nombre, categoria, tono, orden) "
                "SELECT p.id, v.nombre, v.categoria, 'gray', v.orden FROM proyectos p, (VALUES "
                "('Por hacer', 'POR_HACER', 1), ('Cancelada', 'CANCELADA', 2)) "
                "AS v (nombre, categoria, orden)"
            ))

            for number, parent, level, start, end, state in tasks:
                run(text(
                    "INSERT INTO tareas (proyecto_id, tarea_padre_id, nivel, posicion, titulo, "
                    "estado_id, fecha_inicio, fecha_fin, usuario_creacion_id) "
                    "SELECT p.id, :parent, :level, :number, 'Tarea', e.id, "
                    "make_date(2026, 11, :start), make_date(2026, 11, :end), u.id "
                    "FROM proyectos p, usuarios u, estados_tarea_proyecto e WHERE e.orden = :state"
                ), {
                    "parent": parent, "level": level, "number": number, "start": start,
                    "end": end, "state": state,
                })

        def dates():
            with engine.connect() as connection:
                connection.execute(text(f'SET search_path TO "{schema}"'))

                return {
                    number: (start, end)
                    for number, start, end in connection.execute(text(
                        "SELECT id, extract(day FROM fecha_inicio)::int, "
                        "extract(day FROM fecha_fin)::int FROM tareas ORDER BY id"
                    ))
                }

        flask("db", "upgrade", AFTER_DEPENDENCIES)

        written = {number: (start, end) for number, _p, _l, start, end, _s in tasks}
        expected = written | {1: (5, 20), 2: (9, 20), 10: (8, None)}
        assert dates() == expected

        flask("db", "downgrade", BEFORE_DEPENDENCIES)
        assert dates() == expected
