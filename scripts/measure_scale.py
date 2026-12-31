"""Mide cómo responde TicketNode con muchos datos (RNF-001 a RNF-004).

Cualquiera puede repetir las cifras de rendimiento de la documentación con un comando:

    python scripts/measure_scale.py                      # unos 20 000 tickets, 5 repeticiones
    python scripts/measure_scale.py --tickets 5000 --repeats 3

Qué hace:

1. Crea un **esquema desechable** (`wd_scale`) dentro de `ticketnode_test` y lo borra al
   terminar (con `--keep` se conserva para mirarlo). Nunca toca `ticketnode_dev` ni los datos
   de nadie: la base sale de `TEST_DATABASE_URL`, pasada por la misma protección que usan
   las pruebas (`tests/database.py`, `checked_database_url`).
2. Carga lo mismo que una instalación de demostración (roles, catálogos, el equipo, los
   108 tickets, los activos, los proyectos y un Administrador) y **multiplica los tickets** copiando, con
   SQL, cada ticket con su historial, solicitantes, técnicos, comentarios y períodos de SLA
   hasta llegar al total pedido. También multiplica los activos (`--assets`), con sus
   entregas, y vincula un equipo a uno de cada dos tickets, y agrega proyectos de 2 000 tareas
   (la meta de `docs/13`) hasta llegar a `--tasks`, con sus personas, comentarios, etiquetas y
   campos, sus documentos, su registro, sus reglas y lo que contó cada semana, y tres años de
   ausencias del personal.
3. Recorre las pantallas principales con un usuario de cada rol, con la aplicación en el
   mismo proceso (sin red ni servidor web), y para cada una anota el tiempo de respuesta
   (mediana y percentil 95 de las repeticiones) y las consultas a la base que hace.
4. Ejecuta dos pasadas del planificador: la primera encuentra todo lo atrasado y la segunda es la
   de cada minuto, cuando no hay casi nada que hacer.

Lo que mide es la aplicación (consultas, plantillas y Python), no un navegador ni una red:
los tiempos dependen del equipo, y lo que se compara entre ejecuciones es el orden de
magnitud y que el número de consultas no crezca con los datos. Termina con error si alguna
pantalla responde un error del servidor.
"""

import argparse
import math
import os
import shutil
import statistics
import sys
import tempfile
import time
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv

# `config.py` ya carga el `.env`, pero la base de pruebas se lee antes de importarlo.
load_dotenv(ROOT / ".env")

from sqlalchemy import create_engine, event, text

from src.ticketnode import create_app
from src.ticketnode.extensions import db
from src.ticketnode.formatting import local_day
from src.ticketnode.models import Role, User
from src.ticketnode.projects.fields import add_field
from src.ticketnode.projects.labels import add_label
from src.ticketnode.projects.portfolios import create_portfolio
from src.ticketnode.projects.rules import add_rule, switch_rule
from src.ticketnode.projects.service import create_project
from src.ticketnode.projects.sprints import create_sprint, start_sprint
from src.ticketnode.scheduler import run_once
from src.ticketnode.security import hash_password
from src.ticketnode.seeds import (
    seed_catalogs,
    seed_demo_assets,
    seed_demo_groups,
    seed_demo_projects,
    seed_demo_tickets,
    seed_demo_users,
    seed_roles,
)
from src.ticketnode.sla.periods import current_time
from src.ticketnode.tasks.recurring import add_recurring
from tests.database import checked_database_url

SCHEMA = "wd_scale"
PASSWORD = "MedirEscala-2026!"
ADMIN_USERNAME = "admin.escala"

# Cada proyecto de escala: 100 fases con 19 tareas.
PHASES, TASKS_PER_PHASE = 100, 19
PROJECT_TASKS = PHASES * (TASKS_PER_PHASE + 1)
PROJECT_FIELDS = (
    ("Proveedor", "TEXTO", ""),
    ("Costo", "NUMERO", ""),
    ("Entrega", "FECHA", ""),
    ("Sede", "LISTA", "Norte\nCentro\nSur"),
)

# Tablas hijas de un ticket que se copian con él. Se dejan fuera los adjuntos (su nombre
# interno es único), los vínculos con artículos, los bloqueos de edición y las relaciones
# (apuntan a dos tickets).
CHILD_TABLES = (
    "historial_ticket",
    "tickets_solicitantes",
    "tickets_tecnicos",
    "comentarios",
    "tickets_sla_periodos",
    "validaciones",
)


def scoped_url(base_url: str) -> str:
    """La misma URL con las conexiones dirigidas al esquema desechable."""
    from sqlalchemy.engine import make_url

    url = make_url(base_url).update_query_dict({"options": f"-csearch_path={SCHEMA}"})

    return url.render_as_string(hide_password=False)


def build_app(base_url: str, scratch: Path):
    return create_app(
        {
            "APP_ENV": "development",
            "SECRET_KEY": "m" * 48,
            "SQLALCHEMY_DATABASE_URI": base_url,
            "SQLALCHEMY_ENGINE_OPTIONS": {"connect_args": {"options": f"-csearch_path={SCHEMA}"}},
            "WTF_CSRF_ENABLED": False,
            "SESSION_COOKIE_SECURE": False,
            "UPLOADS_DIR": str(scratch / "uploads"),
            "BACKUPS_DIR": str(scratch / "backups"),
            "LOG_DIR": str(scratch / "logs"),
            "SCHEDULER_HEARTBEAT_FILE": str(scratch / "heartbeat.json"),
            "LOG_LEVEL": "ERROR",
        }
    )


def load_demo_data() -> int:
    """Lo mismo que una instalación de demostración; devuelve cuántos tickets hay."""
    db.create_all()
    seed_roles()
    seed_catalogs()
    seed_demo_users(PASSWORD)
    seed_demo_groups()
    seed_demo_tickets()
    seed_demo_assets()
    seed_demo_projects()

    admin_role = db.session.scalar(db.select(Role).where(Role.codigo == "ADMINISTRADOR"))
    db.session.add(
        User(
            nombre="Admin",
            apellido="Escala",
            username=ADMIN_USERNAME,
            email="admin.escala@ticketnode.local",
            password_hash=hash_password(PASSWORD),
            rol_id=admin_role.id,
        )
    )
    db.session.commit()

    return db.session.scalar(text("SELECT count(*) FROM tickets"))


def update_statistics() -> None:
    """`ANALYZE` de las tablas de este esquema. Sin decir cuáles, PostgreSQL recorre la base entera
    y retiene hasta el final las de las pruebas que se ejecuten a la vez."""
    tables = db.session.scalars(
        text("SELECT quote_ident(tablename) FROM pg_tables WHERE schemaname = current_schema()")
    ).all()
    db.session.execute(text(f"ANALYZE {', '.join(tables)}"))
    db.session.commit()


def columns_of(table: str, *, skip: tuple[str, ...]) -> list[str]:
    """Las columnas que se pueden copiar (sin las que genera la base ni las de `skip`)."""
    rows = db.session.execute(
        text(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name = :t "
            "AND is_generated = 'NEVER' ORDER BY ordinal_position"
        ),
        {"t": table},
    )

    return [name for (name,) in rows if name not in skip]


def multiply_tickets(target: int) -> int:
    """Copia los tickets (con sus datos asociados) hasta llegar a `target`."""
    original = db.session.scalar(text("SELECT count(*) FROM tickets"))
    copies = max(0, math.ceil((target - original) / original))

    if copies == 0:
        return original

    db.session.execute(
        text(
            "CREATE TEMP TABLE tmap ON COMMIT DROP AS "
            "SELECT t.id AS old_id, nextval(pg_get_serial_sequence('tickets', 'id')) AS new_id "
            "FROM tickets t CROSS JOIN generate_series(1, :copies)"
        ),
        {"copies": copies},
    )

    cols = ", ".join(columns_of("tickets", skip=("id", "public_id")))
    db.session.execute(
        text(
            f"INSERT INTO tickets (id, {cols}) "
            f"SELECT m.new_id, {', '.join('t.' + c for c in cols.split(', '))} "
            "FROM tickets t JOIN tmap m ON m.old_id = t.id"
        )
    )

    for table in CHILD_TABLES:
        cols = columns_of(table, skip=("id", "ticket_id"))
        db.session.execute(
            text(
                f"INSERT INTO {table} (ticket_id, {', '.join(cols)}) "
                f"SELECT m.new_id, {', '.join('c.' + c for c in cols)} "
                f"FROM {table} c JOIN tmap m ON m.old_id = c.ticket_id"
            )
        )

    db.session.commit()
    update_statistics()

    return db.session.scalar(text("SELECT count(*) FROM tickets"))


def multiply_assets(target: int) -> int:
    """Copia los activos con su asignación vigente hasta llegar a `target` y vincula un equipo
    a uno de cada dos tickets."""
    original = db.session.scalar(text("SELECT count(*) FROM activos"))
    copies = max(0, math.ceil((target - original) / original))

    if copies:
        cols = ", ".join(columns_of("activos", skip=("id", "codigo", "numero_serie")))
        db.session.execute(
            text(
                f"INSERT INTO activos (codigo, {cols}) SELECT codigo || '-' || n, {cols} "
                "FROM activos CROSS JOIN generate_series(1, :copies) AS n"
            ),
            {"copies": copies},
        )
        db.session.execute(
            text(
                "INSERT INTO activos_asignaciones (activo_id, usuario_id, fecha_inicio) "
                "SELECT c.id, s.usuario_id, s.fecha_inicio FROM activos_asignaciones s "
                "JOIN activos a ON a.id = s.activo_id AND s.fecha_fin IS NULL "
                "JOIN activos c ON c.codigo LIKE a.codigo || '-%'"
            )
        )

    # Los identificadores de los activos son consecutivos: el resto reparte los tickets.
    db.session.execute(
        text(
            "INSERT INTO tickets_activos (ticket_id, activo_id, usuario_creacion_id) "
            "SELECT t.id, a.id, t.creado_por_usuario_id FROM tickets t "
            "JOIN activos a ON a.id = 1 + (t.id / 2) % (SELECT count(*) FROM activos) "
            "WHERE t.id % 2 = 0 ON CONFLICT DO NOTHING"
        )
    )
    db.session.commit()
    update_statistics()

    return db.session.scalar(text("SELECT count(*) FROM activos"))


# Un proyecto que lleva meses: cada fase dura una semana, las tres primeras cuartas partes están
# hechas, dos fases van en curso y el resto está por hacer. Casi todas las tareas tienen a alguien y
# una de cada tres, dos comentarios. Las que van en curso son su sprint activo.
_PROJECT_SQL = (
    """
    INSERT INTO tareas (proyecto_id, nivel, posicion, titulo, estado_id, usuario_creacion_id,
                        fecha_inicio, fecha_fin)
    SELECT :project, 1, n, 'Fase ' || n,
           CASE WHEN n <= :finished THEN :done ELSE :todo END, :author,
           date_trunc('week', current_date)::date + (n - :finished - 1) * 7,
           date_trunc('week', current_date)::date + (n - :finished - 1) * 7 + 4
    FROM generate_series(1, :phases) AS n
    """,
    """
    INSERT INTO tareas (proyecto_id, tarea_padre_id, nivel, posicion, titulo, descripcion,
                        estado_id, usuario_creacion_id, fecha_inicio, fecha_fin, fecha_fin_real,
                        estimacion)
    SELECT :project, f.id, 2, n,
           (ARRAY['Revisar', 'Comprar', 'Instalar', 'Probar', 'Documentar'])[1 + n % 5] || ' '
           || (ARRAY['impresora', 'servidor', 'red', 'respaldo'])[1 + f.posicion % 4] || ' ' || n,
           repeat('Detalle de lo que hay que hacer, con el proveedor y la sucursal. ', 4),
           CASE WHEN f.posicion <= :finished THEN :done
                WHEN f.posicion <= :finished + 2 THEN :doing ELSE :todo END,
           :author, f.fecha_inicio, f.fecha_inicio + 2 + n % 3,
           CASE WHEN f.posicion <= :finished THEN f.fecha_fin END, 4
    FROM tareas f CROSS JOIN generate_series(1, :per_phase) AS n
    WHERE f.proyecto_id = :project AND f.nivel = 1
    """,
    """
    INSERT INTO tareas_responsables (tarea_id, usuario_id, asignado_por_usuario_id)
    SELECT id, (CAST(:staff AS bigint[]))[1 + id % cardinality(CAST(:staff AS bigint[]))], :author
    FROM tareas WHERE proyecto_id = :project AND nivel = 2 AND id % 5 > 0
    """,
    """
    INSERT INTO comentarios (tarea_id, autor_usuario_id, contenido, tipo)
    SELECT id, :author, 'Avisé al proveedor y quedó de responder.', 'INTERNO'
    FROM tareas CROSS JOIN generate_series(1, 2)
    WHERE proyecto_id = :project AND nivel = 2 AND id % 3 = 0
    """,
    """
    INSERT INTO tareas_etiquetas (tarea_id, etiqueta_id, proyecto_id)
    SELECT t.id, e.id, t.proyecto_id FROM tareas t
    JOIN etiquetas e ON e.proyecto_id = t.proyecto_id
    WHERE t.proyecto_id = :project AND (t.id + e.id) % 4 = 0
    """,
    """
    INSERT INTO valores_campo (tarea_id, campo_id, proyecto_id, valor_texto, valor_numero,
                               valor_fecha, valor_opcion_id)
    SELECT t.id, c.id, t.proyecto_id,
           CASE c.tipo WHEN 'TEXTO' THEN 'Proveedor ' || t.id % 40 END,
           CASE c.tipo WHEN 'NUMERO' THEN t.id % 1000 END,
           CASE c.tipo WHEN 'FECHA' THEN current_date + (t.id % 60)::int END,
           CASE c.tipo WHEN 'LISTA' THEN
               (SELECT min(o.id) + t.id % 3 FROM opciones_campo o WHERE o.campo_id = c.id) END
    FROM tareas t JOIN campos_personalizados c ON c.proyecto_id = t.proyecto_id
    WHERE t.proyecto_id = :project AND t.nivel = 2 AND (t.id + c.id) % 3 > 0
    """,
    # Cada una espera a la de su mismo lugar en la fase anterior y, cada diez fases, todas a la
    # primera: atrasar una sola puede mover cientos.
    """
    INSERT INTO tareas_dependencias (proyecto_id, predecesora_id, sucesora_id, tipo, dias_espera,
                                     agregada_por_usuario_id)
    SELECT t.proyecto_id, a.id, t.id, CASE WHEN t.posicion % 4 = 0 THEN 'II' ELSE 'FI' END, 0,
           :author
    FROM tareas t JOIN tareas f ON f.id = t.tarea_padre_id
    JOIN tareas g ON g.proyecto_id = f.proyecto_id AND g.nivel = 1 AND g.posicion = f.posicion - 1
    JOIN tareas a ON a.tarea_padre_id = g.id
                 AND a.posicion = CASE WHEN f.posicion % 10 = 0 THEN 1 ELSE t.posicion END
    WHERE t.proyecto_id = :project
    """,
    """
    UPDATE tareas SET orden_backlog = id * 1024 WHERE proyecto_id = :project
    """,
    """
    INSERT INTO tareas_sprints (proyecto_id, sprint_id, tarea_id, agregada_por_usuario_id)
    SELECT proyecto_id, :sprint, id, :author FROM tareas
    WHERE proyecto_id = :project AND nivel = 2 AND estado_id = :doing
    """,
)


# El sprint activo lleva dos semanas, y cada tarea suya cambió tres veces de estado: es lo que leen
# los gráficos de su avance.
SPRINT_DAYS = 14
_SPRINT_SQL = (
    """
    UPDATE sprints SET fecha_iniciado = now() - interval '13 days' WHERE id = :sprint
    """,
    """
    UPDATE tareas_sprints SET fecha_inicio = now() - interval '14 days' WHERE sprint_id = :sprint
    """,
    """
    INSERT INTO historial_proyecto
        (proyecto_id, tarea_id, fecha_hora, actor_usuario_id, tipo_evento, valor_nuevo, contexto)
    SELECT s.proyecto_id, s.tarea_id, now() - (13 - n * 4) * interval '1 day', :author,
           'TAREA_ESTADO_CAMBIADO', '{"estado": "En curso"}',
           jsonb_build_object('categoria', CASE WHEN n = 1 THEN 'HECHA' ELSE 'EN_CURSO' END)
    FROM tareas_sprints s CROSS JOIN generate_series(0, 2) AS n
    WHERE s.sprint_id = :sprint
    """,
)


# Medio año de historia para las métricas de flujo: cada tarea se creó, se empezó, volvió atrás una
# vez y se retomó, y las hechas se terminaron. Son cuatro o cinco cambios por tarea.
_FLOW_SQL = (
    """
    INSERT INTO historial_proyecto
        (proyecto_id, tarea_id, fecha_hora, actor_usuario_id, tipo_evento, valor_nuevo, contexto)
    SELECT t.proyecto_id, t.id, now() - (180 - t.id % 150 - n * (1 + t.id % 6)) * interval '1 day',
           :author, CASE n WHEN 0 THEN 'TAREA_CREADA' ELSE 'TAREA_ESTADO_CAMBIADO' END,
           '{"estado": "En curso"}',
           jsonb_build_object('categoria',
               (ARRAY['POR_HACER', 'EN_CURSO', 'POR_HACER', 'EN_CURSO', 'HECHA'])[n + 1])
    FROM tareas t CROSS JOIN generate_series(0, 4) AS n
    WHERE t.proyecto_id = :project AND t.nivel = 2 AND (n < 4 OR t.estado_id = :done)
    """,
)


# Una versión publicada por cada diez fases y otra en marcha, y un error por revisar por cada ticket
# de un centenar.
WAITING_ERRORS = 100
_RELEASE_SQL = (
    """
    INSERT INTO versiones (proyecto_id, numero, nombre, estado, notas, usuario_creacion_id,
                           fecha_terminada, terminada_por_usuario_id)
    SELECT :project, n, '1.' || n,
           CASE WHEN n <= :finished / 10 THEN 'PUBLICADA' ELSE 'PLANIFICADA' END,
           CASE WHEN n <= :finished / 10 THEN '## Novedades' END, :author,
           CASE WHEN n <= :finished / 10 THEN now() END,
           CASE WHEN n <= :finished / 10 THEN CAST(:author AS bigint) END
    FROM generate_series(1, :finished / 10 + 1) AS n
    """,
    """
    UPDATE tareas t SET version_proyecto_id = v.id
    FROM tareas f, versiones v
    WHERE t.tarea_padre_id = f.id AND f.proyecto_id = :project AND v.proyecto_id = :project
      AND v.numero = 1 + (f.posicion - 1) / 10 AND t.nivel = 2
    """,
    "UPDATE proyectos SET recibe_errores = TRUE WHERE id = :project",
    """
    INSERT INTO errores_escalados (proyecto_id, ticket_id, titulo, descripcion,
                                   escalado_por_usuario_id)
    SELECT :project, id, titulo, descripcion, :author FROM tickets ORDER BY id LIMIT :errors
    """,
)


# Casi un año de contar cómo va cada semana, treinta documentos con cinco versiones y un registro
# de trescientos elementos, uno de cada tres ya cerrado.
_RECORDS_SQL = (
    """
    INSERT INTO actualizaciones_estado (proyecto_id, salud, texto, salud_calculada, avance,
                                        fecha_hora, usuario_id)
    SELECT :project, (ARRAY['EN_PLAZO', 'EN_RIESGO', 'ATRASADO'])[1 + n % 3],
           repeat('Seguimos con las compras y falta una respuesta del proveedor. ', 5),
           'EN_PLAZO', 100 - 2 * n, now() - n * interval '7 days', :author
    FROM generate_series(1, 40) AS n
    """,
    """
    INSERT INTO documentos_proyecto (proyecto_id, numero, tipo, titulo, contenido,
                                     usuario_creacion_id, version)
    SELECT :project, n, (ARRAY['ACTA', 'ESPECIFICACION', 'MANUAL', 'OTRO'])[1 + n % 4],
           'Documento ' || n,
           repeat(E'## Acuerdos\\n\\n- Revisar el **respaldo** de cada sede\\n- Avisar\\n\\n', 60),
           :author, 5
    FROM generate_series(1, 30) AS n
    """,
    """
    INSERT INTO documentos_proyecto_versiones (documento_id, numero, tipo, titulo, contenido,
                                               usuario_id)
    SELECT id, n, tipo, titulo, contenido, :author
    FROM documentos_proyecto CROSS JOIN generate_series(1, 5) AS n
    WHERE proyecto_id = :project
    """,
    """
    INSERT INTO registro_raid (proyecto_id, numero, tipo, titulo, detalle, probabilidad, impacto,
                               responsable_id, fecha_revision, estado, fecha_cierre,
                               cerrado_por_usuario_id, usuario_creacion_id)
    SELECT :project, n, (ARRAY['RIESGO', 'SUPUESTO', 'PROBLEMA', 'DECISION'])[1 + n % 4],
           'Elemento ' || n, repeat('Lo que se sabe hasta ahora. ', 8),
           CASE WHEN n % 4 = 0 THEN 1 + n % 3 END, CASE WHEN n % 2 = 0 THEN 1 + n % 3 END,
           (CAST(:staff AS bigint[]))[1 + n % cardinality(CAST(:staff AS bigint[]))],
           current_date + n % 60 - 20, CASE WHEN n % 3 = 0 THEN 'DESCARTADO' ELSE 'ABIERTO' END,
           CASE WHEN n % 3 = 0 THEN now() END,
           CASE WHEN n % 3 = 0 THEN CAST(:author AS bigint) END, :author
    FROM generate_series(1, 300) AS n
    """,
)

# Cada tarea de la fase puso en marcha todas las reglas una vez.
_RUNS_SQL = """
    INSERT INTO ejecuciones_automatizacion (proyecto_id, automatizacion_id, tarea_id, fecha_hora,
                                            usuario_id, hecho, omitido)
    SELECT t.proyecto_id, r.id, t.id, now() - (t.id % 180) * interval '1 day', :author,
           '["avisó a los Responsables del proyecto"]', '[]'
    FROM tareas t JOIN automatizaciones r ON r.proyecto_id = t.proyecto_id
    WHERE t.proyecto_id = :project AND t.nivel = 2
"""

# Tres días cada mes, tres años hacia atrás y tres meses hacia adelante.
_ABSENCES_SQL = """
    INSERT INTO ausencias (usuario_id, motivo, fecha_inicio, fecha_fin, usuario_creacion_id)
    SELECT u, 'VACACIONES', current_date + n * 30 + 2, current_date + n * 30 + 4, u
    FROM unnest(CAST(:staff AS bigint[])) AS u CROSS JOIN generate_series(-36, 3) AS n
"""


def add_automation(project, values: dict, *, actor: User, today) -> None:
    """Seis reglas encendidas, dos de ellas a la espera de lo que vence, y diez tareas que se
    repiten."""
    for index, when in enumerate(("CATEGORIA:HECHA", "ASIGNADA", "VENCIDA") * 2, start=1):
        rule = add_rule(
            project,
            {"nombre": f"Regla {index}", "evento": when, "accion_aviso": "GESTION"},
            actor=actor,
        )
        switch_rule(rule, True, actor=actor)
        rule.encendida_desde = today - timedelta(days=60)

    for index in range(1, 11):
        add_recurring(
            project,
            {
                "titulo": f"Revisar el respaldo {index}",
                "frecuencia": "SEMANAL",
                "cada": "1",
                "dias_semana": [1 + index % 5],
                "fecha_inicio": str(today),
                "plazo": "2",
            },
            actor=actor,
            assignee_ids=[values["staff"][index % len(values["staff"])]],
        )

    db.session.flush()
    db.session.execute(text(_RUNS_SQL), values)


def add_projects(target: int) -> int:
    """Agrega proyectos de 2 000 tareas hasta llegar a `target`; devuelve cuántas tareas hay."""
    count = text("SELECT count(*) FROM tareas")
    today = local_day(current_time())
    admin = db.session.scalar(db.select(User).where(User.username == ADMIN_USERNAME))
    staff = db.session.scalars(
        db.select(User.id)
        .join(Role)
        .where(Role.codigo.in_(("TECNICO", "SUPERVISOR")))
        .order_by(User.id)
    ).all()

    for number in range(math.ceil((target - db.session.scalar(count)) / PROJECT_TASKS)):
        project = create_project(
            {"nombre": f"Proyecto de escala {number + 1}", "metodologia": "SCRUM"},
            actor=admin,
            member_ids=staff,
        )

        for index in range(6):
            add_label(project, {"nombre": f"Etiqueta {index + 1}", "tono": "blue"}, actor=admin)

        for name, kind, options in PROJECT_FIELDS:
            add_field(project, name, kind, options, actor=admin)

        db.session.flush()
        db.session.expire(project)
        states = {state.categoria: state.id for state in project.estados_tarea}
        values = {
            "project": project.id,
            "author": admin.id,
            "staff": staff,
            "phases": PHASES,
            "finished": PHASES * 3 // 4,
            "per_phase": TASKS_PER_PHASE,
            "errors": WAITING_ERRORS,
            "todo": states["POR_HACER"],
            "doing": states["EN_CURSO"],
            "done": states["HECHA"],
        }

        sprint = create_sprint(
            project,
            {
                "nombre": "Sprint 1",
                "fecha_inicio": str(today - timedelta(days=SPRINT_DAYS - 1)),
                "fecha_fin": str(today),
                "capacidad": "100",
            },
            actor=admin,
        )
        values["sprint"] = sprint.id

        for statement in _PROJECT_SQL:
            db.session.execute(text(statement), values)

        start_sprint(sprint, actor=admin)
        db.session.flush()

        for statement in _SPRINT_SQL + _FLOW_SQL + _RELEASE_SQL + _RECORDS_SQL:
            db.session.execute(text(statement), values)

        add_automation(project, values, actor=admin, today=today)

    db.session.execute(text("DELETE FROM ausencias"))
    db.session.execute(text(_ABSENCES_SQL), {"staff": staff})
    team_projects = text("SELECT id FROM proyectos WHERE metodologia <> 'PERSONAL'")
    create_portfolio(
        {"nombre": "Portafolio de escala"},
        db.session.scalars(team_projects).all(),
        actor=admin,
    )
    db.session.commit()
    update_statistics()

    return db.session.scalar(count)


def pick_users() -> dict[str, tuple[str, list[str]]]:
    """Un usuario por rol y las pantallas que recorre."""

    def first(role, order="u.username"):
        return db.session.scalar(
            text(
                "SELECT u.username FROM usuarios u JOIN roles r ON r.id = u.rol_id "
                f"WHERE r.codigo = :r ORDER BY {order} LIMIT 1"
            ),
            {"r": role},
        )

    busiest_technician = db.session.execute(
        text(
            "SELECT u.id, u.username FROM usuarios u JOIN tickets_tecnicos a ON a.tecnico_id = u.id "
            "WHERE a.fecha_desasignacion IS NULL GROUP BY u.id, u.username "
            "ORDER BY count(*) DESC LIMIT 1"
        )
    ).one()
    requester = db.session.execute(
        text(
            "SELECT u.id, u.username FROM usuarios u "
            "JOIN tickets_solicitantes s ON s.solicitante_id = u.id "
            "GROUP BY u.id, u.username ORDER BY count(*) DESC LIMIT 1"
        )
    ).one()
    # Un ticket de ese solicitante (el que más historial tiene): otro podría no verlo.
    requester_ticket = db.session.scalar(
        text(
            "SELECT t.public_id FROM tickets t "
            "JOIN tickets_solicitantes s ON s.ticket_id = t.id AND s.fecha_retiro IS NULL "
            "JOIN historial_ticket h ON h.ticket_id = t.id "
            "WHERE s.solicitante_id = :u GROUP BY t.public_id ORDER BY count(*) DESC LIMIT 1"
        ),
        {"u": requester.id},
    )
    some_ticket = db.session.scalar(
        text(
            "SELECT t.public_id FROM tickets t JOIN historial_ticket h ON h.ticket_id = t.id "
            "GROUP BY t.public_id ORDER BY count(*) DESC LIMIT 1"
        )
    )
    busiest_asset = db.session.scalar(
        text(
            "SELECT activo_id FROM tickets_activos GROUP BY activo_id "
            "ORDER BY count(*) DESC LIMIT 1"
        )
    )

    # El proyecto con más tareas y, de ellas, la que tiene más comentarios.
    project, task = db.session.execute(
        text(
            "SELECT p.public_id, t.public_id FROM proyectos p JOIN tareas t ON t.proyecto_id = p.id "
            "JOIN comentarios c ON c.tarea_id = t.id "
            "WHERE p.id = (SELECT proyecto_id FROM tareas WHERE proyecto_id IS NOT NULL "
            "GROUP BY proyecto_id ORDER BY count(*) DESC, proyecto_id LIMIT 1) "
            "GROUP BY p.public_id, t.public_id, t.id ORDER BY count(*) DESC, t.id LIMIT 1"
        )
    ).one()
    portfolio = db.session.scalar(text("SELECT max(id) FROM portafolios"))
    rule = db.session.scalar(
        text(
            "SELECT automatizacion_id FROM ejecuciones_automatizacion e "
            "JOIN proyectos p ON p.id = e.proyecto_id WHERE p.public_id = :p "
            "GROUP BY automatizacion_id ORDER BY count(*) DESC, automatizacion_id LIMIT 1"
        ),
        {"p": project},
    )

    return {
        "Solicitante": (
            requester.username,
            [
                "/dashboard",
                "/tickets",
                "/tickets?vista=todos",
                f"/tickets/{requester_ticket}",
                "/notifications",
                "/knowledge",
            ],
        ),
        "Técnico": (
            busiest_technician.username,
            [
                "/dashboard",
                "/tickets",
                "/tickets?vista=todos&q=impresora",
                "/tickets?activos=1&sla=riesgo",
                f"/tickets/{some_ticket}",
                "/workload",
                "/reports",
                "/knowledge",
                "/assets",
                "/assets?ciclo=revisar",
                "/assets?q=torres",
                f"/assets/{busiest_asset}",
                "/my-tasks",
                "/calendar",
                "/calendar?vista=semana",
                "/projects",
                "/projects/templates",
                f"/projects/{project}",
                f"/projects/{project}/backlog",
                f"/projects/{project}/backlog?todas=1",
                f"/projects/{project}/sprints/1",
                f"/projects/{project}/metrics",
                f"/projects/{project}/flow",
                f"/projects/{project}/flow?periodo=180",
                f"/projects/{project}/releases",
                f"/projects/{project}/releases/1",
                f"/projects/{project}/triage",
                f"/projects/{project}/list",
                f"/projects/{project}/list?q=impresora",
                f"/projects/{project}/board",
                f"/projects/{project}/table",
                f"/projects/{project}/gantt",
                f"/projects/{project}/table?q=respaldo&agrupar=responsable",
                f"/projects/{project}/news",
                f"/projects/{project}/history",
                f"/projects/{project}/updates",
                f"/projects/{project}/report",
                f"/projects/{project}/documents",
                f"/projects/{project}/documents?q=respaldo",
                f"/projects/{project}/documents/1",
                f"/projects/{project}/raid",
                f"/projects/{project}/raid/1",
                f"/projects/{project}/automation",
                f"/projects/{project}/rules/{rule}",
                "/projects/portfolios",
                f"/projects/portfolios/{portfolio}",
                "/absences",
                "/absences?cuando=anteriores",
                f"/workload/people/{busiest_technician.id}",
                f"/tasks/{task}",
            ],
        ),
        "Supervisor": (
            first("SUPERVISOR"),
            [
                "/dashboard",
                "/workload",
                "/workload/weekly",
                "/projects/overview",
                f"/reassign?origen={busiest_technician.id}",
                "/reports?periodo=365",
                "/reports/assets?periodo=365",
                "/reports/projects?periodo=365",
                "/tickets?sin_actividad=1",
            ],
        ),
        "Administrador": (
            ADMIN_USERNAME,
            [
                "/dashboard",
                "/admin",
                "/admin/audit",
                "/admin/system",
                "/admin/settings/seguridad",
            ],
        ),
    }


def percentile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    index = min(len(ordered) - 1, math.ceil(fraction * len(ordered)) - 1)

    return ordered[max(index, 0)]


def measure(app, repeats: int) -> tuple[list[tuple], list[float], list[str]]:
    """Recorre las pantallas; devuelve las filas, todos los tiempos y los errores."""
    counter = {"queries": 0}

    with app.app_context():
        engine = db.engine

        @event.listens_for(engine, "before_cursor_execute")
        def count_query(*args):
            counter["queries"] += 1

        plan = pick_users()

    rows, all_times, errors = [], [], []

    for role, (username, paths) in plan.items():
        client = app.test_client()
        response = client.post("/login", data={"username": username, "password": PASSWORD})

        if response.status_code != 302:
            errors.append(f"{role}: no pudo iniciar sesión ({response.status_code})")
            continue

        for path in paths:
            times, queries, status = [], 0, None

            for attempt in range(repeats + 1):
                counter["queries"] = 0
                start = time.perf_counter()
                response = client.get(path)
                elapsed = (time.perf_counter() - start) * 1000
                status = response.status_code

                if status >= 500 or status == 404:
                    errors.append(f"{role}: GET {path} → {status}")
                    break

                if attempt:  # la primera pasada calienta cachés y no cuenta
                    times.append(elapsed)
                    queries = counter["queries"]

            if times:
                all_times.extend(times)
                rows.append(
                    (role, path, status, statistics.median(times), percentile(times, 0.95), queries)
                )

    return rows, all_times, errors


def measure_scheduler(app) -> list[float]:
    """Cuánto tardan dos pasadas seguidas del planificador, en segundos."""
    times = []

    with app.app_context():
        for _ in range(2):
            start = time.perf_counter()
            result = run_once()
            times.append(time.perf_counter() - start)
            db.session.remove()

            if result.failures:
                raise RuntimeError(f"El planificador tuvo {result.failures} fallos.")

    return times


def print_report(sizes: dict[str, int], rows, all_times, repeats: int) -> None:
    print()
    print("  ·  ".join(f"{name}: {size:,}" for name, size in sizes.items()))
    print(f"Repeticiones por pantalla: {repeats}")
    print()
    print(f"{'Rol':<14}{'Pantalla':<46}{'HTTP':>5}{'Mediana':>10}{'p95':>9}{'Consultas':>11}")

    for role, path, status, median, p95, queries in rows:
        print(f"{role:<14}{path[:45]:<46}{status:>5}{median:>8.0f} ms{p95:>6.0f} ms{queries:>11}")

    print()
    print(
        f"Todas las pantallas: mediana {statistics.median(all_times):.0f} ms, "
        f"p95 {percentile(all_times, 0.95):.0f} ms, máximo {max(all_times):.0f} ms "
        f"({len(all_times)} medidas)"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--tickets", type=int, default=20000, help="total de tickets (20000)")
    parser.add_argument("--assets", type=int, default=2000, help="total de activos (2000)")
    parser.add_argument("--tasks", type=int, default=20000, help="total de tareas (20000)")
    parser.add_argument("--repeats", type=int, default=5, help="repeticiones por pantalla (5)")
    parser.add_argument("--keep", action="store_true", help="no borrar el esquema al terminar")
    args = parser.parse_args()

    base_url = checked_database_url()
    admin_engine = create_engine(base_url)
    scratch = Path(tempfile.mkdtemp(prefix="wd-escala-"))

    with admin_engine.begin() as connection:
        connection.execute(text(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE'))
        connection.execute(text(f'CREATE SCHEMA "{SCHEMA}"'))

    try:
        app = build_app(scoped_url(base_url), scratch)

        with app.app_context():
            print("Cargando los datos de demostración...", flush=True)
            demo_tickets = load_demo_data()
            print(f"Multiplicando {demo_tickets} tickets hasta {args.tickets:,}...", flush=True)
            start = time.perf_counter()
            sizes = {
                "Tickets": multiply_tickets(args.tickets),
                "eventos de historial": db.session.scalar(
                    text("SELECT count(*) FROM historial_ticket")
                ),
                "activos": multiply_assets(args.assets),
                "tareas": add_projects(args.tasks),
            }
            print(f"Listo en {time.perf_counter() - start:.1f} s. Midiendo...", flush=True)

        rows, all_times, errors = measure(app, args.repeats)

        if all_times:
            print_report(sizes, rows, all_times, args.repeats)
            first, usual = measure_scheduler(app)
            print(f"Planificador: {first:.1f} s la primera pasada y {usual:.2f} s la siguiente")

        for error in errors:
            print(f"ERROR: {error}")

        return 1 if errors or not all_times else 0
    finally:
        if args.keep:
            print(f"Esquema conservado: {SCHEMA} en ticketnode_test.")
        else:
            with admin_engine.begin() as connection:
                connection.execute(text(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE'))

        admin_engine.dispose()
        shutil.rmtree(scratch, ignore_errors=True)


if __name__ == "__main__":
    # Para que los textos con tildes se escriban igual por una tubería de Windows.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    os.environ.setdefault("PYTHONUTF8", "1")
    raise SystemExit(main())
