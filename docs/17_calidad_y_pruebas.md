# 17. Calidad y pruebas

Cómo se ejecutan y se organizan los tests de TicketNode, cómo se aísla cada uno de la base de desarrollo y qué comprueba el análisis estático. El relato de cada prueba importante (qué defiende, qué error destapó y con qué mutaciones se validó) está en `14_historial_de_implementacion.md`; el estado de cada requisito y la prueba que lo defiende, en `15_trazabilidad_del_mvp.md`.

---

## Tests

TicketNode utiliza `pytest`.

La suite dispone actualmente de:

```text
7313 tests
```

Los tests cubren, por área (la tabla de más abajo las lista): autenticación y sesiones; usuarios y autorización; catálogos; el núcleo de tickets y todo su ciclo de vida (con las carreras entre dos personas probadas con dos hilos); SLA, calendario laboral y planificador; notificaciones internas; los comandos que cargan datos de demostración; y la plataforma.

Hay siete redes de seguridad que no dependen de recordar nada al añadir código:

- **`tests/test_route_protection.py` y `tests/test_route_authorization.py`** recorren el mapa de rutas real: toda ruta exige sesión, toda ruta POST exige token CSRF, el ticket ajeno responde 404 y el rol sin permiso, 403. Una ruta nueva queda cubierta sin tocar el test.
- **`tests/test_pages_smoke.py`** abre todas las pantallas con los 108 tickets de demostración para cada rol y vigila un **presupuesto de consultas** por petición: si una pantalla empieza a hacer una consulta por fila, falla aunque funcione bien con pocos datos.
- **`tests/test_migrations.py`** comprueba que las migraciones suben, coinciden con los modelos (`db check`), bajan y vuelven a subir, y que una instalación construida **solo con ellas** sigue los pasos de la [guía de instalación](16_instalacion_y_operacion.md) y deja lo esperado en la base de datos (secuencias, valores por defecto y restricciones, que `db check` no ve).
- **`tests/test_docs_coherence.py`** exige que cada variable de entorno, comando propio, migración y ruta figuren en la [guía de instalación](16_instalacion_y_operacion.md), `.env.example` y `PROJECT_CONTEXT.md`, y que la matriz de trazabilidad (`15_trazabilidad_del_mvp.md`) cubra cada requisito.
- **`tests/test_security_headers.py`** vigila las cabeceras de seguridad de todas las respuestas y la forma común de los errores JSON.
- **`tests/test_data_integrity.py`** recorre el esquema: ninguna clave foránea borra en cascada y toda tabla de eventos (auditoría, historial y las que vengan) rechaza que se modifiquen o borren sus filas. Una tabla nueva queda cubierta sin tocar el test.
- **`tests/test_browser_views.py`** hace lo mismo con la Lista, el Tablero y la Tabla: arrastrar, cambiar un dato en su lugar, deshacer y el panel lateral, también con el teclado y sin JavaScript. **`tests/test_browser_work.py`**, con «Mis tareas», las tareas de un ticket y los vínculos. **`tests/test_browser_productivity.py`**, con las vistas guardadas, la selección de varias tareas, los atajos y el aviso de novedades. **`tests/test_browser_gantt.py`**, con el Gantt: además de su uso, traza 39 cronogramas (`tests/gantt_routes_audit.js`) y falla si una flecha pasa por detrás de una barra ajena o entra por el lado equivocado. **`tests/test_browser_gantt_edit.py`** mueve, alarga y une barras con el mouse y el teclado, y compara lo que calcula el navegador con lo que calcula el servidor en 60 proyectos al azar. **`tests/test_browser_baselines.py`** guarda una línea base, la compara y reprograma tras un feriado nuevo, en los dos temas y en el celular. **`tests/test_browser_calendar.py`** comprueba que cada barra del calendario quede sobre sus días y sin tapar a otra, y que las capas se apliquen solas. **`tests/test_browser_templates.py`** recorre las plantillas, desde la galería hasta el Gantt del proyecto creado. **`tests/test_browser_backlog.py`** ordena y mueve tareas entre sprints, y **`tests/test_browser_metrics.py`** lee los gráficos con el mouse y el teclado. **`tests/test_browser_releases.py`** lleva un error desde el ticket hasta el backlog y publica una versión. **`tests/test_browser_flow.py`** lee las métricas de flujo, y **`tests/test_browser_absences.py`** registra y anula una ausencia. **`tests/test_browser_workload.py`** recorre la carga por semana en los dos temas y en tres anchos. **`tests/test_browser_health.py`** cuenta cómo va un proyecto, recorre el panel y comprueba que lo impreso salga claro y sin menús. **`tests/test_browser_portfolios.py`** arma un portafolio y comprueba que las barras, los meses y la línea de hoy de su hoja de ruta estén alineados, en los dos temas y en tres anchos. **`tests/test_browser_reports.py`** revisa el dashboard y los tres reportes con datos de todo, lee un gráfico con el teclado y comprueba qué queda al imprimir. **`tests/test_browser_documents.py`** escribe un documento con los botones del formato, cierra un riesgo y registra el problema que dejó. **`tests/test_browser_automation.py`** crea una regla, la enciende y la quita, y programa una tarea que se repite sin JavaScript.
- **`tests/test_browser.py`** abre TicketNode en un navegador de verdad (Playwright, con el Edge del equipo): cada pantalla con cada rol, sin errores de JavaScript ni violaciones de la política de contenido, y una prueba por cada script propio. También comprueba el tema: cómo se aplica antes de pintar, que el modo oscuro de Bootstrap no aporta ningún color propio (los del tema oscuro son los tokens) y, desde `v1.1.0`, que cada pantalla y lo que se abre en ella (menús, modal, aviso, visor de imágenes) pasan la auditoría de accesibilidad en los dos temas. Así se descubrió que la casilla «marcar todos» de la reasignación nunca había funcionado.

El detalle de qué cubre cada módulo y cuántos tests aportó cada entrega está en [`docs/14_historial_de_implementacion.md`](14_historial_de_implementacion.md).

Para ejecutarlos hacen falta el entorno virtual activo, PostgreSQL en ejecución, la base `ticketnode_test` creada y `TEST_DATABASE_URL` definida en `.env` (ver [Configuración de PostgreSQL](16_instalacion_y_operacion.md#configuración-de-postgresql) y [Variables de entorno](16_instalacion_y_operacion.md#variables-de-entorno)). No hace falta aplicar migraciones ni cargar datos: la suite crea sus propias tablas. `requirements-dev.txt` trae lo necesario, incluido `pytest-xdist` para ejecutarla en paralelo y Playwright para las pruebas en el navegador. Esas pruebas usan el **Microsoft Edge** que trae Windows, sin descargar navegadores; si no está, se saltan (como las de los respaldos sin `pg_dump`). Para usar otro: `TICKETNODE_TEST_BROWSER=chrome`, o `chromium` después de `playwright install chromium`.

### Ejecutar los tests

| Qué quieres | Comando |
| --- | --- |
| **Solo lo que cambiaste** respecto de `main` (lo normal al desarrollar) | `python -m pytest --changed -n 6` |
| **La suite completa**, en paralelo | `python -m pytest -n 6` |
| La suite completa, en serie | `python -m pytest` |
| Solo un área | `python -m pytest -m sla` |
| Varias áreas | `python -m pytest -m "tickets or notifications"` |
| Solo los tests que no usan la base de datos (segundos) | `python -m pytest -m unit` |
| Un archivo o un solo test | `python -m pytest tests/test_worktime.py` · `python -m pytest tests/test_worktime.py::nombre_del_test` |
| Solo lo que falló la última vez | `python -m pytest --lf` |
| Los 10 tests más lentos | `python -m pytest --durations=10` |

Cada test lleva el marcador de su **área** (la lista de módulos de cada una está en `tests/areas.py`):

| Área | Qué cubre |
| --- | --- |
| `platform` | La aplicación, las rutas, el layout, el formato, los comandos, la auditoría y la propia suite |
| `auth` | Autenticación, sesiones, contraseñas, roles y «Mi cuenta» |
| `users` | Administración de usuarios |
| `absences` | Las ausencias del personal |
| `groups` | Grupos, miembros y supervisores responsables |
| `catalogs` | Catálogos de tickets, motivos de espera, estados y transiciones |
| `tickets` | El núcleo de tickets y todo su ciclo de vida |
| `knowledge` | La base de conocimiento: artículos, permisos y búsqueda |
| `dashboards` | Los dashboards por rol y la carga de trabajo |
| `reports` | Los reportes operativos, sus definiciones y la exportación a CSV y Excel |
| `backups` | Los respaldos, la restauración, el estado del sistema y la retención |
| `sla` | Tiempo laboral, calendario, políticas y períodos de SLA |
| `notifications` | Notificaciones internas y los avisos por eventos |
| `seeds` | Los comandos que cargan datos de demostración |
| `browser` | TicketNode en un navegador de verdad: JavaScript, política de contenido y caché |
| `unit` | Se asigna sola a los tests que no usan la base de datos |

**Qué correr mientras desarrollas.** Las áreas se apoyan unas en otras (los servicios de tickets alimentan al SLA, a los avisos y a los datos de demostración), así que según lo que toques basta con:

| Si tocas | Corre |
| --- | --- |
| `tickets/` | `-m "tickets or sla or notifications or seeds"` |
| `sla/` o `worktime.py` | `-m "sla or tickets or seeds"` |
| `notifications/` | `-m "notifications or tickets"` |
| `auth/`, `security/` o `account/` | `-m "auth or platform"` |
| `users/`, `groups/` o `catalogs/` | `-m "users or groups or catalogs"` |
| `seeds/` | `-m seeds` |
| Una plantilla, CSS o JavaScript | El área de esa pantalla, `-m platform` y `-m browser` |
| Modelos o migraciones | El área que los usa y `tests/test_migrations.py` |
| Solo documentación | `tests/test_docs_coherence.py` |

**Cuándo correr qué** (regla del 2026-12-26; reemplaza a la del 2026-12-06). La suite había llegado a 17 minutos y se corría en cada entrega, aunque el cambio no saliera de su área. Ahora:

| Cuándo | Qué se corre |
| --- | --- |
| Al desarrollar y en cada entrega | Ruff y las pruebas de lo que cambió: `python -m pytest --changed -n 6`, o el área con `-m` |
| Si solo cambia documentación | `python -m pytest tests/test_docs_coherence.py` |
| Al terminar las mejoras previstas después del MVP | **La suite completa**: `python -m pytest -n 6` |

**`--changed`** (`tests/changes.py`) mira qué archivos son distintos de `main`, confirmados o no, y deja solo las pruebas de sus áreas, los módulos de prueba que cambiaste, los recorridos en el navegador de esas pantallas y las pruebas rápidas que vigilan el conjunto. Al empezar dice qué eligió. Con `--changed=otra-rama` compara con otra. Si cambió algo que usa toda la aplicación (la configuración, una plantilla base, los tokens), lo anuncia como «compartido»: eso solo lo cubre entero la suite completa. Si cambió la preparación común de las pruebas (`tests/conftest.py`, `tests/database.py`), elige todas, y ahí conviene usar `-m`.

**Cuánto tarda.** El objetivo es que la suite completa no pase de **5 minutos** con `-n 6`. La estimación, por partes, es de 4 a 6 minutos; el tiempo de una pasada entera se anotará aquí cuando se ejecute.

| Parte | Antes | Ahora |
| --- | --- | --- |
| Una cuarta parte de las pruebas sin navegador (`-n 6`) | 164 s | 55 s (otra cuarta parte, con el equipo desocupado) |
| Las pruebas en el navegador (`-n 4`) | 416 s | 157 s |
| Las migraciones | 125 s | 50 s |

Influye mucho lo que haga el equipo a la vez: con un programa ajeno ocupando dos núcleos, todo tardaba casi el doble. El número de `-n` conviene que sea el de núcleos físicos; con 8 o más, en este equipo, aparecen errores al preparar las tablas.

Ninguna prueba puede quedarse esperando para siempre: a los 2 minutos, `faulthandler_timeout` (`pytest.ini`) la corta y muestra dónde estaba.

Un módulo de tests nuevo debe añadirse a `tests/areas.py`: si no pertenece a ningún área, la recolección de pytest falla diciéndolo (así ninguno queda fuera de las ejecuciones por área).

### Cómo se aísla cada test

Los tests utilizan exclusivamente:

```text
ticketnode_test
```

La protección es `checked_database_url` (en `tests/database.py`): si la base de `TEST_DATABASE_URL` no se llama `ticketnode_test`, la suite se niega a ejecutarse, y todo lo que crea o vacía tablas la llama antes de tocar nada. `tests/test_suite_infrastructure.py` comprueba que rechaza cualquier otra base (por ejemplo, `ticketnode_dev`).

Preparar una base limpia para cada uno de los miles de tests era lo que más tiempo consumía (el 83 % del total en una muestra medida), así que la suite trabaja así:

- **El esquema se crea una vez** por sesión (una vez por proceso al ejecutar en paralelo) y se elimina al terminar.
- **Entre un test y el siguiente solo se vacían las tablas que quedaron con filas** y se reinician las secuencias, en un solo viaje a la base: cada test sigue empezando con la base vacía y los identificadores en 1. No se envuelve cada test en una transacción que se deshace, porque la aplicación y los tests dependen de confirmaciones reales (`now()` cambia entre transacciones y los tests con hilos usan conexiones distintas).
- **La aplicación se crea una vez por proceso** y cada test la recibe como nueva: su configuración vuelve a ser la original. Los que necesitan otra configuración crean la suya.
- **Las tablas de prueba son `UNLOGGED`** y se confirma sin esperar al disco: son datos que se tiran. Una tabla que un test cree y que apunte a ellas tiene que serlo también.
- **Los estados caros de construir se guardan en una instantánea** (`prepared`, `seeded` y `refreshed` en `conftest.py`, o `remember` para uno propio). Los 108 tickets de demostración se cargan una sola vez, aunque haya seis procesos, y cada test restaura una copia exacta en milisegundos. Las pruebas de esos datos cargan solo los tickets que miran.
- **No se repite lo que no agrega nada.** Las pantallas de acción se abren con un ticket de cada clase (31 clases) y no con los 108, y en el navegador el Técnico y el Supervisor solo recorren las pantallas que para ellos son distintas.
- **Lo que deja una ejecución interrumpida se borra** al empezar la siguiente.
- **En paralelo, cada proceso trabaja en su propio esquema de PostgreSQL** (`wd_test_gw0`, `wd_test_gw1`...) dentro de la misma base `ticketnode_test`: no hay que crear bases nuevas y la protección sigue valiendo. Los esquemas se borran de a un proceso por vez: varios borrados a la vez agotan la memoria de bloqueos de PostgreSQL.
- **Las conexiones a PostgreSQL se reutilizan entre tests.** Se toman de una reserva del proceso: en Windows, abrir una cuesta unos 54 ms (PostgreSQL crea un proceso por conexión). Al terminar el test, cada conexión vuelve a la reserva limpia: sin transacción abierta, con la configuración de sesión restablecida y sin bloqueos. Una prueba comprueba que el test siguiente la encuentra así.
- **Argon2id barato, solo en la suite.** Los tests inician sesión miles de veces, y con los parámetros de producción (64 MiB, 3 pasadas y 4 hilos) en seis procesos a la vez los hilos competían por los núcleos. La suite usa Argon2id con parámetros mínimos: sigue siendo el mismo algoritmo y el mismo código de login, pero cuesta milisegundos. La producción no cambia: una prueba comprueba los parámetros reales (`build_password_hasher`) contra el mínimo de OWASP, y los comandos que las pruebas de migraciones lanzan en otro proceso usan los reales.
- **El hash de la contraseña de prueba se calcula una sola vez** por proceso.

Ejecuta **una sola suite a la vez**: todas comparten `ticketnode_test` (y, en paralelo, los mismos nombres de esquema), de modo que dos ejecuciones simultáneas se estorban y fallan de forma aleatoria. Cierra también lo que use mucho procesador.

---

## Calidad de código

TicketNode utiliza Ruff para análisis estático.

Ejecutar:

```bash
ruff check src/ticketnode tests
```

El objetivo es mantener el código libre de errores básicos de estilo, imports innecesarios y determinados problemas detectables de forma automática.

`ruff.toml` conserva las reglas por defecto de Ruff y añade un límite de complejidad para `src/ticketnode`: ninguna función supera 12 de complejidad ciclomática, 12 ramas ni 50 sentencias. Si Ruff señala una función, la solución es partirla en piezas con nombre, no subir el límite.

Ruff complementa, pero no sustituye, la revisión lógica del código.
