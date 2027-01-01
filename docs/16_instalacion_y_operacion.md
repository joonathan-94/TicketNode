# 16. Instalación y operación

Todo lo necesario para instalar TicketNode desde cero, configurarlo, ponerlo en marcha y mantenerlo: requisitos, PostgreSQL, variables de entorno, la preparación inicial, el planificador, los respaldos, la actualización de una instalación existente, los comandos, la solución de problemas y la referencia técnica (rutas, health check, seguridad, errores y logs). El [README](../README.md) tiene la versión corta para probarlo en unos minutos.

Estas instrucciones se siguieron paso a paso en una instalación limpia real (un clon nuevo, un entorno nuevo y una base nueva; ver `14_historial_de_implementacion.md`, `v1.0.0`, entrega 6).

---

## Requisitos

Para ejecutar TicketNode localmente se requiere:

| Requisito | Versión | Notas |
| --- | --- | --- |
| Python | 3.14 | Es la versión con la que se desarrolla y se prueba TicketNode (instalación limpia incluida); no se ha probado con otras. En Windows, marca "Add python.exe to PATH" al instalarlo. |
| PostgreSQL | Una versión reciente | TicketNode se desarrolla con PostgreSQL 18. Debe estar **instalado y en ejecución**. |
| Git | Cualquier versión reciente | Para clonar el repositorio. |

No hace falta Docker ni ningún servicio externo.

Comprueba lo que ya tienes instalado:

```bash
python --version
psql --version
git --version
```

En Windows, si `python` no se reconoce, prueba con `py`. Si `psql` no se reconoce, PostgreSQL puede estar instalado pero fuera del `PATH`: más adelante se explica cómo abrir su consola sin necesidad de él.

---

## Instalación

### 1. Clonar el repositorio

```bash
git clone https://github.com/joonathan-94/TicketNode.git
cd TicketNode
```

A partir de aquí, **todos los comandos se ejecutan desde esta carpeta** (la raíz del proyecto, donde están `README.md` y `src/`).

---

### 2. Crear el entorno virtual

El entorno virtual mantiene las dependencias de TicketNode separadas del resto de tu equipo.

```bash
python -m venv .venv
```

Actívalo según tu terminal:

| Terminal | Comando |
| --- | --- |
| Git Bash (Windows) | `source .venv/Scripts/activate` |
| PowerShell (Windows) | `.venv\Scripts\Activate.ps1` |
| CMD (Windows) | `.venv\Scripts\activate.bat` |
| macOS y Linux | `source .venv/bin/activate` |

Sabrás que está activo porque la línea de comandos empieza con `(.venv)`. Cada vez que abras una terminal nueva para trabajar con TicketNode, tendrás que activarlo otra vez.

Si PowerShell se niega a ejecutar el script por la política de ejecución, ejecuta una sola vez `Set-ExecutionPolicy -Scope CurrentUser -ExecutionPolicy RemoteSigned` y vuelve a intentarlo, o usa CMD o Git Bash.

---

### 3. Instalar dependencias

Para desarrollo:

```bash
python -m pip install -r requirements-dev.txt
```

Esto instala tanto las dependencias necesarias para ejecutar TicketNode como las herramientas de testing y análisis estático.

Para instalar únicamente las dependencias de ejecución:

```bash
python -m pip install -r requirements.txt
```

Para comprobar que quedaron instaladas:

```bash
python -m pip show flask
```

---

## Configuración de PostgreSQL

TicketNode utiliza dos bases de datos locales separadas:

```text
ticketnode_dev
ticketnode_test
```

`ticketnode_dev` es la base de la aplicación: ahí viven tus usuarios, catálogos y tickets.

`ticketnode_test` se utiliza exclusivamente para los tests automatizados. Cada test **borra y vuelve a crear las tablas** antes de empezar, por eso nunca deben apuntar a `ticketnode_dev` (TicketNode lo impide: ver [Tests](17_calidad_y_pruebas.md#tests)).

Ambas pertenecen a un rol PostgreSQL dedicado, `ticketnode_app`, para que la aplicación no tenga que usar el superusuario.

### 1. Abrir la consola de PostgreSQL

Las sentencias de abajo se ejecutan una sola vez, como el superusuario `postgres` (con la contraseña que elegiste al instalar PostgreSQL). Usa la opción que prefieras:

- **`psql`:** desde el menú Inicio abre **SQL Shell (psql)** y pulsa Enter en cada valor propuesto hasta que pida la contraseña de `postgres`. Si `psql` está en el `PATH`, también sirve `psql -U postgres`.
- **pgAdmin:** conéctate al servidor, haz clic derecho sobre la base `postgres` y elige **Query Tool**. Ejecuta **cada sentencia por separado** (selecciónala y pulsa ejecutar): `CREATE DATABASE` no puede ir dentro de un lote de varias sentencias.

### 2. Crear el rol y las bases de datos

```sql
CREATE ROLE ticketnode_app WITH LOGIN PASSWORD 'elige-una-contraseña';

CREATE DATABASE ticketnode_dev OWNER ticketnode_app;

CREATE DATABASE ticketnode_test OWNER ticketnode_app;
```

- Cambia `elige-una-contraseña` por una contraseña tuya. La necesitarás en el archivo `.env`; para uso local conviene una sin símbolos (ver [Variables de entorno](#variables-de-entorno)).
- Que `ticketnode_app` sea el **propietario** de las dos bases es importante: desde PostgreSQL 15, un rol que no es propietario de la base no puede crear tablas en ella por defecto, y las migraciones fallarían.
- Si el rol o las bases ya existen, PostgreSQL responde `already exists` (o "ya existe"): puedes continuar.
- En `psql`, `\l` lista las bases creadas y `\q` cierra la consola.

Las credenciales reales deben definirse únicamente en el archivo `.env` local.

---

## Variables de entorno

TicketNode lee su configuración de un archivo `.env` ubicado en la raíz del proyecto. Ese archivo **no se versiona** porque contiene secretos; el repositorio incluye `.env.example` como plantilla.

### 1. Copiar la plantilla

| Terminal | Comando |
| --- | --- |
| Git Bash, macOS y Linux | `cp .env.example .env` |
| PowerShell | `Copy-Item .env.example .env` |
| CMD | `copy .env.example .env` |

### 2. Generar la `SECRET_KEY`

`SECRET_KEY` es la clave con la que Flask firma la cookie de sesión. Cada instalación debe tener la suya: genérala con este comando y copia el resultado (64 caracteres).

```bash
python -c "import secrets; print(secrets.token_hex(32))"
```

### 3. Completar tres valores

La plantilla ya trae valores razonables para casi todo. Edita `.env` y completa solo estas tres líneas:

```env
SECRET_KEY=pega-aqui-la-clave-generada

DATABASE_URL=postgresql+psycopg://ticketnode_app:TU_CONTRASENA@localhost:5432/ticketnode_dev

TEST_DATABASE_URL=postgresql+psycopg://ticketnode_app:TU_CONTRASENA@localhost:5432/ticketnode_test
```

La dirección de conexión tiene este formato:

```text
postgresql+psycopg://USUARIO:CONTRASEÑA@SERVIDOR:PUERTO/BASE
```

- `TU_CONTRASENA` es la contraseña que le pusiste al rol `ticketnode_app`.
- Si la contraseña tiene símbolos, deben escribirse codificados en la dirección: `@` → `%40`, `:` → `%3A`, `/` → `%2F`, `#` → `%23`, `?` → `%3F` y `%` → `%25`. Para un equipo local, lo más simple es una contraseña sin símbolos.
- `5432` es el puerto habitual de PostgreSQL; cámbialo si lo instalaste con otro.
- `TEST_DATABASE_URL` **nunca** debe apuntar a `ticketnode_dev`: la suite se niega a ejecutarse si la base no se llama `ticketnode_test`.

No deben versionarse credenciales reales: `.env` está en `.gitignore`, y `git status` no debería mostrarlo.

### Todas las variables

Solo `SECRET_KEY` y `DATABASE_URL` son obligatorias para arrancar la aplicación; `TEST_DATABASE_URL` hace falta únicamente para los tests. El resto tiene un valor por defecto.

| Variable | Valor por defecto | Para qué sirve |
| --- | --- | --- |
| `APP_ENV` | `development` | Entorno: `development`, `testing` o `production` (en minúsculas; otro valor impide arrancar). Con `production`, `seed-demo` y `seed-demo-tickets` se niegan a ejecutarse. |
| `APP_TIMEZONE` | `America/Santiago` | Zona horaria en la que se muestran las fechas (nombre de la base IANA, por ejemplo `Europe/Madrid`). |
| `SECRET_KEY` | — (obligatoria) | Clave que firma las sesiones. |
| `SESSION_COOKIE_SECURE` | `false` | `false` mientras uses HTTP local; `true` solo con HTTPS. |
| `DATABASE_URL` | — (obligatoria) | Conexión a la base de la aplicación (`ticketnode_dev`). |
| `TEST_DATABASE_URL` | — | Conexión a la base de los tests (`ticketnode_test`). |
| `DATABASE_POOL_SIZE` y `DATABASE_MAX_OVERFLOW` | `10` y `10` | Conexiones con la base que mantiene abiertas cada proceso, y cuántas más puede abrir en un momento de mucha carga. |
| `DATABASE_POOL_TIMEOUT_SECONDS` | `10` | Segundos que una petición espera una conexión libre antes de responder «inténtalo en unos segundos» en vez de quedarse colgada. |
| `DATABASE_POOL_RECYCLE_SECONDS` | `1800` | Las conexiones más antiguas que esto se renuevan. `0`: nunca. |
| `DATABASE_STATEMENT_TIMEOUT_SECONDS` | `30` | Lo más que puede durar una consulta. `0`: sin límite. |
| `DATABASE_LOCK_TIMEOUT_SECONDS` | `10` | Lo más que una consulta espera a que otra suelte un dato que necesita. Debe ser menor que el anterior. `0`: sin límite. |
| `DATABASE_IDLE_TRANSACTION_TIMEOUT_SECONDS` | `60` | Lo más que puede quedar abierta una transacción sin hacer nada (así nunca retiene datos que otros esperan). `0`: sin límite. |
| `LOGIN_MAX_FAILED_ATTEMPTS` | `5` | Intentos fallidos de inicio de sesión antes de bloquear la cuenta. |
| `LOGIN_LOCK_MINUTES` | `15` | Minutos que dura ese bloqueo. |
| `LOGIN_MAX_FAILED_PER_IP` | `20` | Intentos fallidos desde un mismo equipo (IP), en cualquier cuenta y dentro de `LOGIN_LOCK_MINUTES`, antes de rechazar los siguientes desde ese equipo. Frena a quien prueba pocas contraseñas en muchas cuentas. `0` lo desactiva: útil si todas las personas usan TicketNode desde el mismo equipo. |
| `PASSWORD_MIN_LENGTH` | `12` | Longitud mínima de las contraseñas (entre 8 y 128). |
| `SESSION_IDLE_MINUTES` | `30` | Minutos de inactividad tras los cuales se cierra la sesión. Solo cuenta lo que hace la persona: la consulta automática de la campana de notificaciones no renueva la sesión. |
| `SESSION_MAX_HOURS` | `8` | Duración máxima de una sesión, aunque se use todo el tiempo. |
| `UPLOAD_MAX_BYTES` | `10485760` (10 MB) | Tamaño máximo de cada archivo adjunto, en bytes. Debe ser mayor que cero. |
| `UPLOAD_MAX_FILES_PER_TICKET` | `20` | Cantidad máxima de archivos activos por ticket. Debe ser mayor que cero. |
| `UPLOADS_DIR` | `instance/uploads` | Carpeta donde se guardan los adjuntos (fuera de `static/`, no se versiona). |
| `BACKUPS_DIR` | `instance/backups` | Carpeta de los [respaldos](#respaldos). Conviene que esté en otro disco que la base y los adjuntos. No puede estar dentro de `static/` ni de `UPLOADS_DIR` (ni al revés): TicketNode no arranca así. |
| `PG_BIN_DIR` | — | Carpeta de `pg_dump`, `pg_restore` y `psql` si no están en el `PATH` (en Windows, por ejemplo, `C:\Program Files\PostgreSQL\18\bin`). |
| `RETENTION_NOTIFICATIONS_ENABLED` y `RETENTION_NOTIFICATIONS_DAYS` | `false` y `90` | Si se eliminan las notificaciones leídas y a partir de cuántos días. Ver [La retención](18_guia_de_uso.md#la-retención). |
| `RETENTION_AUTH_EVENTS_ENABLED` y `RETENTION_AUTH_EVENTS_DAYS` | `false` y `365` | Lo mismo con el registro de accesos (al menos 30 días). |
| `RETENTION_DELETED_FILES_ENABLED` y `RETENTION_DELETED_FILES_DAYS` | `false` y `90` | Si se borra del disco el archivo de un adjunto eliminado, y cuántos días después. |
| `RETENTION_ABSENCES_ENABLED` y `RETENTION_ABSENCES_DAYS` | `false` y `365` | Si se eliminan las ausencias del personal que ya terminaron o se anularon, y cuántos días después (al menos 30). |
| `RETENTION_BACKUPS_ENABLED` y `RETENTION_BACKUPS_KEEP` | `false` y `14` | Si se eliminan los respaldos más antiguos, y cuántos de los más recientes se conservan. |
| `BACKUP_AUTO_ENABLED` y `BACKUP_AUTO_HOUR` | `false` y `2` | Si el planificador crea un respaldo cada día, y desde qué hora (0 a 23, en `APP_TIMEZONE`). Se puede cambiar desde Administración → Carga y planificador. |
| `SCHEDULER_HEARTBEAT_FILE` | `instance/scheduler-heartbeat.json` | Dónde deja el planificador la hora de su última pasada, que muestra **Estado del sistema**. |
| `LOG_DIR` | `instance/logs` | Carpeta de los archivos de log. |
| `COMMENT_EDIT_WINDOW_MINUTES` | `30` | Minutos durante los que el autor de un comentario puede editarlo o eliminarlo (el Supervisor y el Administrador pueden siempre). Debe ser mayor que cero. |
| `REOPEN_WINDOW_DAYS` | `30` | Días, desde el cierre, durante los que un solicitante puede reabrir su ticket (el personal puede siempre). Debe ser mayor que cero. |
| `AUTO_CLOSE_HOURS` | `24` | Horas que un ticket puede estar Resuelto sin que su solicitante lo valide antes de que el planificador lo cierre solo (también si no tiene solicitantes). Debe ser mayor que cero. |
| `DUPLICATE_WINDOW_DAYS` | `30` | Días hacia atrás en los que se buscan tickets parecidos al crear uno. `0` desactiva la advertencia. Máximo 365. |
| `DUPLICATE_MIN_WORDS` | `2` | Palabras del título que deben coincidir para considerarlos parecidos (1 a 5). |
| `ASSET_REVIEW_TICKETS` | `3` | Tickets en los últimos 12 meses con los que un activo se marca «revisar reemplazo». `0` deja de contarlos. Máximo 100. |
| `ASSET_WARRANTY_NOTICE_DAYS` | `30` | Días antes del fin de la garantía de un activo en que se avisa a los Supervisores y Administradores. `0` no avisa. Máximo 365. |
| `SLA_ENABLED` | `true` | Si el SLA se muestra y avisa. Se puede cambiar desde Administración → SLA (el valor guardado reemplaza a esta variable). |
| `AUTO_CLOSE_ENABLED` | `true` | Si el planificador cierra solo los tickets resueltos que nadie valida. Se puede cambiar desde Administración → Cierre y reapertura. |
| `LOCATION_REQUIRED` | `false` | Si la ubicación es obligatoria al crear un ticket. Solo se exige mientras haya alguna ubicación activa. Se puede cambiar desde Administración → Creación de tickets. |
| `PROJECTS_ENABLED` | `true` | Si el módulo de proyectos está encendido. Apagado desaparece del menú y nadie abre sus pantallas; los datos se conservan. Se puede cambiar desde Administración → Proyectos. |
| `SHIFTS_ENABLED` | `false` | Turnos de soporte. Apagados no cambian nada. Se pueden encender desde Administración → Carga y planificador. |
| `SCHEDULER_INTERVAL_SECONDS` | `60` | Cada cuántos segundos revisa el planificador (`run-scheduler`) los avisos de SLA y los cierres automáticos cuando se deja en marcha. Debe ser mayor que cero. |
| `INACTIVE_TICKET_DAYS` | `7` | Días sin ninguna acción del personal para contar un ticket en trabajo como «sin actividad reciente» en la carga de trabajo (los comentarios del solicitante no cuentan). Solo informa. `0` lo desactiva. |
| `WORKLOAD_HIGH_ACTIVE_TICKETS` | `10` | A partir de cuántos tickets activos (ni Resueltos ni Cerrados) se marca a un técnico con «carga alta» en la carga de trabajo. Solo informa: nunca bloquea una asignación. `0` desactiva la marca. Debe ser un entero mayor o igual que cero. |
| `WORKLOAD_HOURS_PER_TICKET` | `2` | Cuántas horas suma cada ticket activo en la carga por semana, de 0 a 40. Es un promedio: un ticket no tiene estimación propia. Con `0` los tickets se cuentan, pero no suman horas. |
| `PROJECT_RISK_OVERDUE_PERCENT` | `10` | Desde qué porcentaje de tareas vencidas, de las que quedan por terminar, un proyecto está «En riesgo». Debe ser menor que el siguiente. |
| `PROJECT_LATE_OVERDUE_PERCENT` | `25` | Desde qué porcentaje está «Atrasado». |
| `PROJECT_RISK_DRIFT_DAYS` | `3` | Desde cuántos días laborales después de lo que decía su última línea base un proyecto está «En riesgo». Debe ser menor que el siguiente. |
| `PROJECT_LATE_DRIFT_DAYS` | `10` | Desde cuántos días laborales está «Atrasado». |
| `INACTIVE_PROJECT_DAYS` | `14` | Tras cuántos días sin cambios el panel marca un proyecto en curso como «sin actividad». `0` desactiva la marca. |
| `EDIT_LOCK_TTL_SECONDS` | `120` | Segundos que dura el bloqueo de edición de un ticket sin renovarse. Debe ser mayor que cero. |
| `EDIT_LOCK_HEARTBEAT_SECONDS` | `45` | Cada cuántos segundos renueva el bloqueo la pantalla de edición mientras está abierta. Debe ser mayor que cero y menor que `EDIT_LOCK_TTL_SECONDS`. |
| `LOG_LEVEL` | `DEBUG` en desarrollo, `INFO` en otro entorno | Nivel de detalle del registro técnico. |
| `LOG_MAX_BYTES` | `5242880` (5 MB) | Tamaño máximo de cada archivo de log. |
| `LOG_BACKUP_COUNT` | `5` | Cantidad de archivos de log antiguos que se conservan. |
| `TICKETNODE_DEMO_PASSWORD` | — | Opcional, solo desarrollo: contraseña de `seed-demo` para ejecutarlo sin que la pida. |

Durante el desarrollo local mediante HTTP debe mantenerse `SESSION_COOKIE_SECURE=false`. En una futura ejecución mediante HTTPS deberá utilizarse `SESSION_COOKIE_SECURE=true`.

---

## Preparación inicial

Con las bases de datos creadas y el archivo `.env` configurado (secciones anteriores), ejecuta estos pasos **en este orden**, con el entorno virtual activado y desde la carpeta del proyecto:

| Paso | Comando | Para qué sirve |
| --- | --- | --- |
| 1 | `db upgrade` | Crea las tablas en PostgreSQL. |
| 2 | `seed-roles` | Carga los cuatro roles del sistema. |
| 3 | `seed-catalogs` | Carga estados y sus transiciones, prioridades con sus objetivos de SLA, la categoría de respaldo, los motivos de cierre, los motivos de espera, los tipos de relación entre tickets y los tipos de proyecto y de tarea. |
| 4 | `create-admin` | Crea tu cuenta de Administrador. |
| 5 | `seed-demo` (opcional) | Carga un equipo de soporte ficticio para probar el sistema. |
| 6 | `run` | Arranca TicketNode. |
| 7 | Desde la interfaz | Crea las categorías y ubicaciones de tu organización. |
| 8 | `seed-demo-tickets` (opcional) | Carga 108 tickets de ejemplo, escritos como los escribiría gente real. Necesita los pasos 3 y 5; crea él mismo las categorías y ubicaciones de la demostración (ver [Tickets de demostración](18_guia_de_uso.md#tener-tickets-con-los-que-probar)). |
| 8 bis | `seed-demo-articles` (opcional) | Carga 11 artículos de ejemplo en la base de conocimiento y vincula cinco con sus tickets (ver [Artículos de demostración](18_guia_de_uso.md#artículos-de-demostración)). |
| 8 ter | `seed-demo-assets` (opcional) | Carga 32 equipos de ejemplo, con quién tiene cada uno y sus tickets (ver [Activos de demostración](18_guia_de_uso.md#activos-de-demostración)). |
| 8 quater | `seed-demo-projects` (opcional) | Carga seis plantillas y cinco proyectos de ejemplo con sus tareas, y las une a los tickets y equipos de la demostración (ver [Proyectos de demostración](18_guia_de_uso.md#proyectos-de-demostración)). |
| 8 quinquies | `seed-demo-absences` (opcional) | Carga cinco ausencias de ejemplo: una en curso, tres próximas y una que ya pasó (ver [Ausencias de demostración](18_guia_de_uso.md#ausencias-de-demostración)). |
| 9 | Desde la interfaz | Crea tu primer ticket. |

Todos los comandos llevan el prefijo `python -m flask --app src.ticketnode` (por ejemplo, `python -m flask --app src.ticketnode seed-roles`). Cada paso se explica a continuación. Si alguno falla, consulta la [solución de problemas](#solución-de-problemas).

---

### Aplicar migraciones

```bash
python -m flask --app src.ticketnode db upgrade
```

Las migraciones actuales crean estas tablas:

- `roles` y `usuarios`: identidad y roles.
- `auditoria_administrativa`: registro inmutable de las acciones administrativas.
- `estados`, `transiciones_estados`, `prioridades`, `categorias`, `ubicaciones`, `motivos_cierre` y `motivos_espera`: catálogos de tickets y las transiciones válidas entre estados.
- `tickets`, `tickets_solicitantes` e `historial_ticket`: los tickets, sus solicitantes y su historial.
- `grupos`, `usuarios_grupos` y `grupos_supervisores`: los grupos de atención, sus técnicos y sus supervisores responsables.
- `tickets_tecnicos` (y la columna `tickets.grupo_id`): los técnicos asignados a cada ticket y su grupo.
- `comentarios`: los comentarios públicos y las notas internas de los tickets.
- `archivos`: los metadatos de los archivos adjuntos (el contenido va a `instance/uploads`, no a la base de datos).
- `validaciones`: la respuesta de cada solicitante a la resolución de un ticket (confirmada o rechazada), por ciclo de resolución.
- `tipos_relacion_ticket` y `tickets_relaciones`: los tipos de relación entre tickets (`DUPLICADO` y `RELACIONADO`) y las relaciones vigentes o quitadas.
- `bloqueos_edicion_tickets`: el bloqueo temporal de edición de un ticket (quién lo edita ahora y hasta cuándo).
- `calendarios_laborales`, `horarios_laborales` y `feriados`: las versiones del calendario laboral, sus franjas por día y sus feriados.
- `politicas_sla`: los objetivos de SLA de cada prioridad (primera respuesta, resolución, umbral de aviso y pausa en espera).
- `tickets_sla_periodos`: los períodos de SLA de cada ticket (los tramos de su vida bajo unas mismas condiciones de SLA, con lo consumido, los vencimientos y cuándo se alcanza el umbral de aviso).
- `notificaciones`: los avisos internos de cada usuario (su contenido no se reescribe; solo cambia si ya los leyó).
- `proyectos`, `proyectos_miembros`, `proyectos_favoritos`, `estados_tarea_proyecto` y `tipos_proyecto`: los proyectos, quién participa en cada uno, los favoritos de cada persona, los estados de sus tareas y el catálogo de tipos.
- `tareas`, `tareas_responsables`, `tareas_verificacion`, `tareas_observadores`, `menciones` y `tipos_tarea`: las tareas de los proyectos, quién las hace y quién las sigue, sus listas de verificación, a quién nombra cada comentario y el catálogo de tipos.
- `historial_proyecto`: lo que pasó en cada proyecto y en sus tareas, de solo añadir.
- `tareas_dependencias`: qué tarea de un proyecto espera a cuál, vigentes y quitadas.

Para comprobar que se aplicaron:

```bash
python -m flask --app src.ticketnode db current
```

La última línea debe ser un identificador seguido de `(head)`. Si no se muestra ninguno, la base sigue vacía y falta ejecutar `db upgrade`.

---

### Cargar roles estructurales

```bash
python -m flask --app src.ticketnode seed-roles
```

Se crean de manera idempotente:

```text
SOLICITANTE
TECNICO
SUPERVISOR
ADMINISTRADOR
```

El comando puede volver a ejecutarse sin duplicar los roles existentes.

---

### Cargar los catálogos iniciales

```bash
python -m flask --app src.ticketnode seed-catalogs
```

Carga, de manera idempotente, los datos que TicketNode necesita para funcionar:

```text
Estados             Nuevo, Asignado, En progreso, En espera, Resuelto, Cerrado
Transiciones        las 20 transiciones válidas entre esos estados
Prioridades         Baja, Media, Alta, Crítica
Categoría           Sin clasificar (categoría de respaldo)
Motivos de cierre   Resolución validada, Cierre directo, Inactividad,
                    Duplicado, Cancelación, Cierre excepcional
Motivos de espera   Información pendiente, Espera de un tercero,
                    Aprobación pendiente, Recurso pendiente, Otro motivo
```

El comando puede volver a ejecutarse sin duplicar nada y sin pisar lo que un Administrador haya renombrado o desactivado.

**Estos comandos no cargan categorías de ejemplo ni ubicaciones.** Dependen de cada organización: una instalación real no debe arrancar con datos ficticios. Se crean desde la interfaz, como se explica en [Configurar categorías y ubicaciones](18_guia_de_uso.md#configurar-categorías-y-ubicaciones). La única excepción es `seed-demo-tickets`, que crea las pocas que necesita la demostración (ver [Tener tickets con los que probar](18_guia_de_uso.md#tener-tickets-con-los-que-probar)).

---

### Crear el Administrador inicial

```bash
python -m flask --app src.ticketnode create-admin
```

El comando solicita:

- nombre;
- apellido;
- username (es lo que escribirás para iniciar sesión): entre 3 y 50 caracteres, solo letras minúsculas, números, punto, guion y guion bajo, empezando por una letra o un número (las mayúsculas se pasan a minúsculas);
- email, con forma de dirección (`algo@dominio.tld`);
- contraseña (no se muestra al escribirla y se pide dos veces).

> **Contraseña oculta en Windows:** ejecuta este comando (y `seed-demo`, que también la pide) en **PowerShell** o **CMD**. En **Git Bash** (MINGW64) la contraseña no se oculta y el comando parece quedarse colgado. En PowerShell no hace falta activar el entorno virtual: `.\.venv\Scripts\python.exe -m flask --app src.ticketnode create-admin`.

Son las mismas reglas que aplica la pantalla de alta de usuarios: el comando usa el mismo servicio. La contraseña debe cumplir la longitud mínima configurada (`PASSWORD_MIN_LENGTH`, 12 caracteres por defecto) y se almacena con Argon2id. Al terminar, el comando responde `Administrador '...' creado correctamente.` y la creación queda en la auditoría como acción del sistema. Si un dato no cumple una regla, el comando dice cuál (por ejemplo, `Username: Usa solo letras minúsculas...`) y no crea nada.

El comando impide crear más de un Administrador inicial: si ya existe uno, responde `Ya existe un usuario con rol ADMINISTRADOR.` Los demás usuarios se crean desde la interfaz, en **Administración → Usuarios**.

---

### Cargar datos de demostración (opcional)

```bash
python -m flask --app src.ticketnode seed-demo
```

Crea un equipo de soporte ficticio de 12 personas (2 supervisores, 4 técnicos y 6 solicitantes) con correos `@ticketnode.local`, útil para mostrar el sistema, y tres grupos de ejemplo (Soporte Redes, Soporte Usuarios y Aplicaciones) con sus técnicos y supervisores responsables. Es idempotente: no duplica a las personas ni a los grupos que ya existan, así que puedes volver a ejecutarlo para cargar solo los grupos. No crea ningún Administrador: usa `create-admin` para crear el tuyo.

- La contraseña común de los usuarios demo se pide al ejecutar el comando (oculta). Para ejecutarlo sin interacción se puede definir la variable de entorno `TICKETNODE_DEMO_PASSWORD`. Nunca se muestra ni se guarda.
- Es idempotente: omite a quien ya exista, sin modificarlo.
- No se ejecuta con `APP_ENV=production`.
- Los usuarios quedan activos y sin cambio de contraseña obligatorio, para poder entrar directamente.

---

## Ejecutar TicketNode

Con el entorno virtual activado y desde la raíz del proyecto:

```bash
python -m flask --app src.ticketnode run --debug
```

La aplicación estará disponible normalmente en:

```text
http://127.0.0.1:5000
```

Abre esa dirección en el navegador e inicia sesión con el Administrador que creaste en el paso 4.

- **Comprobar que todo responde:** abre `http://127.0.0.1:5000/health`. Debe mostrar `"status": "ok"`, lo que confirma que la aplicación y PostgreSQL funcionan.
- **Detenerla:** pulsa `Ctrl+C` en la terminal.
- **`--debug`:** recarga la aplicación cada vez que cambias el código y muestra errores detallados. Úsalo solo en desarrollo.
- **Puerto ocupado:** si el 5000 está en uso (en macOS lo ocupa AirPlay), añade `--port 5001` al comando y abre esa dirección.

---

## Ejecutar el planificador

Los avisos de SLA («próximo a vencer», «vencido» y «primera respuesta vencida»), los de carga alta, el cierre automático de los tickets Resueltos que nadie valida, los avisos de los activos (vida útil cumplida y garantía por vencer), los de las tareas de un proyecto (por vencer y vencidas), los de lo que toca revisar en el registro de un proyecto, el recordatorio semanal de contar cómo va cada proyecto de equipo, las tareas que se repiten, los tickets programados, los recordatorios de las reglas de tickets, las reglas de lo que vence y el respaldo automático los hace un proceso aparte, `run-scheduler`: **la aplicación web no los hace sola**. Es un comando de TicketNode, sin instalar nada más. Ábrelo en **otra terminal**, con el entorno virtual activado y desde la raíz del proyecto, y déjalo abierto mientras uses TicketNode:

```bash
python -m flask --app src.ticketnode run-scheduler
```

Cada 60 segundos (`SCHEDULER_INTERVAL_SECONDS`) revisa la base de datos y escribe una línea solo cuando hizo algo. Para detenerlo, `Ctrl+C`. Su registro técnico va a `instance/logs/scheduler.log`, separado del de la aplicación web (ver [Logging](#logging)).

- **Una sola pasada:** `python -m flask --app src.ticketnode run-scheduler --once` revisa una vez y termina. Es lo que se programa en el Programador de tareas de Windows o en `cron` si prefieres no dejar una terminal abierta (por ejemplo, cada 5 minutos).
- **La primera pasada tras cargar la demostración hace mucho:** los tickets de demostración ya vienen vencidos y resueltos desde hace días, así que el primer `run-scheduler` avisa de todo lo atrasado y cierra los Resueltos de más de 24 horas (en una instalación limpia de prueba: 17 avisos de «próximo a vencer», 35 de «vencido» y 11 tickets cerrados). Es lo esperado; si quieres ver los tickets Resueltos de la demostración sin cerrar, no lo ejecutes todavía.
- **Se puede repetir sin riesgo:** un aviso se envía una sola vez y un ticket se cierra una sola vez, aunque ejecutes el comando varias veces o tengas dos planificadores a la vez.
- **Qué avisa:** cuando un SLA alcanza su umbral, a los técnicos asignados (o a los Supervisores, si no hay técnicos); cuando vence, a los técnicos y a los Supervisores. Los solicitantes nunca reciben avisos de SLA.
- **Qué cierra:** un ticket Resuelto que lleva más de `AUTO_CLOSE_HOURS` horas (24 por defecto) sin que el solicitante lo confirme ni lo rechace. Queda Cerrado con el motivo «Inactividad», el historial lo atribuye al Sistema y avisa al solicitante y a los técnicos. Se puede reabrir como cualquier otro.

---

## Respaldos

Un respaldo guarda **en un solo archivo** todo lo necesario para recuperar TicketNode: la base de datos y los archivos adjuntos. Se crea con un comando, con el entorno virtual activado y desde la raíz del proyecto:

```bash
python -m flask --app src.ticketnode backup-create
```

Necesita `pg_dump`, que viene con PostgreSQL (si no está en el `PATH`, indica su carpeta en `PG_BIN_DIR`). Escribe algo como:

```text
Respaldo creado: ...\instance\backups\ticketnode-respaldo-20261127-183522Z.zip
Contenido: 108 tickets, 17 usuarios y 3 adjuntos (1 KB).
Tamaño: 186 KB.
SHA-256: ba627f3a...
```

- **TicketNode puede seguir en uso mientras tanto.** La base y la lista de adjuntos se leen en un mismo instante, así que el respaldo trae exactamente los archivos que la base conoce, ni uno más ni uno menos.
- **Dónde queda:** en `instance/backups` (o en `BACKUPS_DIR`), con un `.sha256` al lado. El nombre lleva la hora en UTC (la `Z`). Guárdalo también **fuera de este equipo** (otro disco, otro servidor): un respaldo en el mismo disco no sirve si el disco falla.
- **Trata un respaldo como la base misma.** Contiene todo, también las contraseñas cifradas de los usuarios. Ponlo donde solo lo lea quien administra el servidor.
- **Si algo no cuadra, te avisa** (`Aviso: ...`) y crea el respaldo igual: un adjunto cuyo archivo no está en el disco, o uno que cambió desde que se subió.
- **Queda en la auditoría,** con la cuenta del equipo que lo ejecutó, también si falla.

### Comprobar un respaldo

```bash
python -m flask --app src.ticketnode backup-verify
```

Comprueba el más reciente (o el que indiques por su nombre) **sin restaurarlo y sin necesitar la base de datos**, así que también sirve cuando la base se cayó. Revisa:

- la huella del paquete;
- que cada archivo esté entero;
- que no sobre ni falte nada;
- que el volcado de la base se pueda leer;
- y la **firma**: cada respaldo va firmado con una clave que sale de tu `SECRET_KEY`.

Así distingue un respaldo creado por esta instalación de uno alterado o fabricado por otra persona. Termina con `Resultado: el respaldo está completo y es de esta instalación.`, o con la lista de problemas y un error.

Si cambias la `SECRET_KEY`, los respaldos anteriores dirán que su firma «no corresponde». El contenido no cambió, pero TicketNode ya no puede confirmar que sean suyos. Guarda tu `.env` en un lugar seguro y **aparte de los respaldos**: un respaldo nunca incluye el `.env` ni sus secretos.

### Ver los respaldos

```bash
python -m flask --app src.ticketnode backup-list
```

Lista los respaldos del más reciente al más antiguo, con su fecha, tamaño, contenido y firma. Si un `backup-create` se cortó a la mitad, señala lo que dejó para que lo borres.

**Programarlos:** `backup-create` se puede programar en el Programador de tareas de Windows o en `cron` (por ejemplo, cada noche), igual que `run-scheduler --once`. Si dos coinciden, el segundo se rechaza sin hacer nada.

### Restaurar un respaldo

Restaurar **reemplaza la base de datos y los adjuntos** por los del respaldo: se pierde todo lo que se hizo después. Primero **detén TicketNode y el planificador**, y después:

```bash
python -m flask --app src.ticketnode backup-restore ticketnode-respaldo-20261127-183522Z.zip
```

Antes de tocar nada, el comando:

1. **Comprueba el respaldo entero,** como `backup-verify`. No restaura uno alterado, sin firma o firmado con otra clave (salvo que añadas `--accept-other-key`; ver abajo).
2. **Comprueba que encaja con el código.** Un respaldo de una versión anterior de TicketNode se restaura y después te pide `db upgrade`. Uno de una versión más nueva, que este código no conoce, no se restaura.
3. **Comprueba que no haya nadie más conectado** a la base: el servidor web, el planificador o un pgAdmin abierto. Si sabes de qué son esas conexiones, `--ignore-connections` sigue adelante.
4. **Te muestra qué se va a reemplazar** y te pide escribir el nombre de la base para confirmar.
5. **Guarda antes un respaldo de lo que hay ahora,** por si te equivocaste de respaldo.

Después restaura la base **en una sola transacción**: si cualquier cosa falla a mitad, PostgreSQL deshace todo y la base queda exactamente como estaba. Luego cambia la carpeta de adjuntos por la del respaldo y **cierra todas las sesiones**: cada persona vuelve a iniciar sesión, con las cuentas y los permisos del respaldo. Queda en la auditoría, también si falla. Al terminar, vuelve a iniciar TicketNode y el planificador.

- **`--accept-other-key`:** para un respaldo cuya firma «no corresponde» porque cambiaste la `SECRET_KEY` o viene de otra instalación tuya. El contenido se comprueba igual, archivo por archivo; lo que no se puede confirmar es de dónde viene, así que úsalo solo si lo sabes.
- **`--skip-safety-backup`:** no guarda antes lo actual. Úsalo solo si la base está tan dañada que no se puede respaldar; entonces los adjuntos que había quedan en una carpeta aparte, junto a la de adjuntos.
- **En otro equipo** (por ejemplo, tras perder el servidor): instala TicketNode, crea la base vacía, copia tu `.env` (con la misma `SECRET_KEY`) y ejecuta `db upgrade` antes de restaurar, para que el respaldo encaje con el esquema.

### Verlos desde la web

**Administración → Respaldos** muestra los respaldos guardados (fecha, tamaño, contenido, firma y si encajan con el código) y las últimas creaciones y restauraciones de la auditoría, también las fallidas. **Administración → Estado del sistema** muestra cómo están la aplicación, la base de datos, las migraciones, el planificador (cuándo pasó por última vez), el espacio en disco, el último respaldo y los errores del log en las últimas 24 horas. Las dos son solo para el Administrador y solo muestran: crear y restaurar respaldos se hace siempre con los comandos, en el servidor.

---

## Actualizar una instalación existente

Si ya tenías TicketNode funcionando con una versión anterior (por ejemplo, `v0.3.0`) y traes los cambios nuevos con `git pull`, estos son los pasos, con el entorno virtual activado y desde la carpeta del proyecto. **No hace falta recrear la base de datos:** tus datos se conservan.

| Paso | Comando | Para qué sirve |
| --- | --- | --- |
| 1 | `python -m pip install -r requirements-dev.txt` | Instala las dependencias si cambiaron (si no cambiaron, no hace nada). |
| 2 | `python -m flask --app src.ticketnode db upgrade` | Aplica las migraciones nuevas. |
| 3 | `python -m flask --app src.ticketnode seed-catalogs` | Carga lo estructural que las versiones nuevas necesitan: las transiciones entre estados, los motivos de espera, los tipos de relación entre tickets y los objetivos de SLA de cada prioridad. No duplica nada ni pisa lo que hayas renombrado, editado o desactivado. |
| 4 | `python -m flask --app src.ticketnode sla-rebuild` | Calcula el SLA de los tickets que ya tenías (los anteriores al SLA no lo tienen) y completa la fecha de aviso («próximo a vencer») de los períodos que ya estaban en marcha. Solo toca lo que falta y se puede repetir sin riesgo. |
| 5 | `python -m flask --app src.ticketnode run --debug` | Reinicia TicketNode. |
| 6 | `python -m flask --app src.ticketnode run-scheduler` | En otra terminal: deja en marcha el planificador (avisos de SLA, de activos y de tareas, cierre automático y tareas que se repiten). |

Si vienes de una versión anterior a la que incluye el planificador, la migración marca como ya avisado lo que los SLA en marcha habían alcanzado, así que la primera ejecución de `run-scheduler` no te avisa de todo lo atrasado. Lo contrario ocurre con `sla-rebuild` (paso 4): los períodos que crea para tickets antiguos empiezan sin marcas, y el planificador avisará una sola vez de los que ya estén vencidos. Las variables nuevas (`AUTO_CLOSE_HOURS` y `SCHEDULER_INTERVAL_SECONDS`) tienen valor por defecto: no hace falta tocar tu `.env`.

Para comprobarlo, `db current` debe terminar en `(head)` y `db check` no debe encontrar cambios pendientes.

Al pasar de `v2.7.0` a `v2.8.0` conviene saber que:

- **Cuatro migraciones:** el paso 2 las aplica. Sin ellas la aplicación no funciona.
- **Sin variables nuevas** y sin cambios en el planificador.
- **Los tickets anteriores quedan como incidentes**, sin impacto ni urgencia. No hay avisos ni formularios hasta que alguien los cree.

Al pasar de `v2.6.0` a `v2.7.0` conviene saber que:

- **Cuatro migraciones:** el paso 2 las aplica. Sin ellas la aplicación no funciona.
- **El planificador hace más:** los recordatorios de las reglas por tiempo necesitan `run-scheduler` corriendo.
- **Nada cambia solo:** no hay reglas, el reparto de cada grupo y los turnos vienen apagados. `SHIFTS_ENABLED` es la única variable nueva.

Al pasar de `v2.5.0` a `v2.6.0` conviene saber que:

- **Cinco migraciones:** el paso 2 las aplica. Sin ellas la aplicación no funciona.
- **El planificador hace más:** el respaldo automático, los avisos de primera respuesta vencida y de sobrecarga y los tickets programados necesitan `run-scheduler` corriendo.
- **El respaldo automático** se ajusta en Administración; revisa ahí si está encendido y a qué hora.

Al pasar de `v2.4.0` a `v2.5.0` conviene saber que:

- **Tres migraciones** (`create_article_versions`, `add_article_type` y `add_help_articles`): el paso 2 las aplica. Sin ellas la base de conocimiento y la ayuda no funcionan.
- **Cada artículo que ya existía** queda con su versión 1 y como «Artículo».
- **El Administrador gana «Textos de la ayuda»** en Administración. La ayuda no cambia mientras no se edite.

Al pasar de `v2.3.0` a `v2.4.0` conviene saber que:

- **Cinco migraciones** (`add_reading_preferences_to_users`, `create_canned_replies`, `add_category_description_guide`, `add_ticket_search` y `allow_saving_ticket_views`): el paso 2 las aplica. Sin ellas la aplicación no funciona. `add_ticket_search` reescribe la tabla de tickets.
- **Los Supervisores ganan «Respuestas»** y el Administrador, las respuestas predefinidas y la guía de cada categoría. Empiezan vacías.
- **El buscador de arriba** muestra resultados de tickets, artículos, tareas y activos.
- **Los atajos de teclado actúan también en los tickets** para el personal que los tenía activados.

Al pasar de `v2.2.0` a `v2.3.0` conviene saber que:

- **Cinco migraciones** (`create_absences`, `create_project_status_updates`, `create_portfolios`, `create_project_documents_and_raid` y `create_automations_and_recurring_tasks`): el paso 2 las aplica. Sin ellas fallan las ausencias, la reasignación y los proyectos.
- **El personal gana la opción «Ausencias»** en el menú. No cambia ningún ticket ni ningún proyecto.
- **Hay una quinta política de retención,** la de las ausencias antiguas. Empieza apagada.
- **La carga de trabajo gana la pestaña «Por semana»,** que suma tickets y tareas en horas. Cada ticket activo cuenta 2 horas: se cambia en **Administración → Carga y planificador**.
- **Cada proyecto en curso muestra su salud** («En plazo», «En riesgo» o «Atrasado»), calculada con sus fechas. Los límites se cambian en **Administración → Proyectos**.
- **Los Responsables de los proyectos de equipo reciben un recordatorio semanal** para contar cómo van. El primero llega una semana después de actualizar. Se apaga en **Administración → Notificaciones**.
- **Los proyectos ganan los portafolios,** en **Proyectos → Portafolios**. Empiezan vacíos: los arma un Supervisor o el Administrador.
- **Cada proyecto gana dos pestañas:** **Documentos**, que ahora contiene también los archivos, y **Riesgos**, con sus riesgos, supuestos, problemas y decisiones. El planificador avisa cuando toca revisar uno.
- **Y una tercera, «Automatización»:** reglas y tareas que se repiten. Empieza vacía. Las tareas que se repiten y las reglas de lo que vence solo funcionan con `run-scheduler` en marcha.
- **Los datos de demostración ganan estimaciones en horas, la historia de cómo iban tres proyectos, dos portafolios, cinco documentos, once elementos del registro, cuatro reglas y tres tareas que se repiten.** Si ya los cargaste, repite `seed-demo-projects`: agrega lo que falta y no toca nada más.

Al pasar de `v2.1.0` a `v2.2.0` conviene saber que:

- **Dos migraciones** (`create_sprints_and_backlog_order` y `create_releases_and_reported_errors`): el paso 2 las aplica. Sin ellas fallan los proyectos, las tareas y el detalle de los tickets.
- **Los proyectos Scrum ganan la pestaña «Backlog».** Sus tareas pendientes ya están ahí, en el orden de la Lista. En los demás proyectos no cambia nada.
- **Los proyectos Scrum ganan también la pestaña «Métricas»** (sin migración). Se llena al iniciar el primer sprint.
- **Los proyectos Kanban ganan la misma pestaña, con las métricas de flujo** (sin migración). Se calculan con el historial que ya tienes. Los Scrum las ven en **Métricas → Flujo**.
- **En el Tablero,** las tarjetas en curso dicen cuántos días llevan en su columna.
- **Los proyectos Scrum y Kanban ganan la pestaña «Versiones».** Está vacía hasta que se crea la primera. Si tenías un campo personalizado con ese nombre, no cambia: los dos conviven.
- **Ningún proyecto recibe errores de los tickets todavía.** Quien lo gestiona lo activa en su **Configuración**; hasta entonces, los tickets no muestran «Escalar a desarrollo».
- **Los datos de demostración ganan tres sprints y un proyecto,** «Portal de trámites internos», con cinco sprints cerrados. Si ya los cargaste, repite `seed-demo-projects`: los agrega a «Sistema de inventario de la bodega» y pasa sus estimaciones de horas a puntos. También agrega siete versiones, dos errores escalados y once tareas ya terminadas a «Mejoras de la red y el wifi».

Al pasar de `v2.0.0` a `v2.1.0` conviene saber que:

- **Seis migraciones** (`create_task_dependencies`, `allow_saving_gantt_views`, `add_fixed_dates_to_tasks`, `create_project_baselines`, `add_calendar_layers_to_users` y `create_project_templates`): el paso 2 las aplica. Sin ellas no se puede ni iniciar sesión.
- **Una opción nueva en el menú del personal,** «Calendario». Los Solicitantes no ven ningún cambio.
- **Mover una tarea puede mover otras.** Si alguna depende de ella, antes de guardar se muestra cuáles y se pide confirmarlo. Ocurre igual al arrastrarla en el Gantt.
- **Cambia las fechas de las tareas con subtareas:** pasan a ser las de sus subtareas, del primer día al último. Si las habías escrito a mano y quieres conservarlas, anótalas antes o haz un [respaldo](#respaldos).
- **Agregar un feriado no mueve ninguna tarea.** Cada proyecto avisa cuáles quedaron en un día no laboral, y quien lo gestiona las reprograma.
- **La galería de plantillas empieza vacía.** Un Supervisor o el Administrador la llena guardando los proyectos que funcionaron.
- **Los datos de demostración ganan dependencias, una línea base y seis plantillas.** Si ya los cargaste, repite `seed-demo-projects`: las agrega y no toca nada más.

Al pasar de `v1.2.0` a `v2.0.0` conviene saber que:

- **Cinco migraciones** (`create_projects_tables`, `create_tasks_tables`, `create_ticket_tasks_and_task_links`, `create_project_labels_and_custom_fields` y `create_saved_views_and_task_search`): el paso 2 las aplica y no tocan los datos que ya tienes. Sin ellas no se puede ni iniciar sesión.
- **El paso 3 es necesario:** `seed-catalogs` carga los tipos de proyecto y de tarea.
- **Dos opciones nuevas en el menú del personal,** «Proyectos» y «Mis tareas». Los Solicitantes no ven ningún cambio. Si no las vas a usar, el Administrador apaga el módulo en **Administración → Proyectos**.
- **Un ticket con tareas pendientes no se puede resolver.** Solo afecta a los tickets a los que alguien les agregue tareas.
- **El planificador avisa también de las tareas** por vencer y vencidas.
- **Los proyectos empiezan vacíos.** Para verlos con contenido, carga los [proyectos de demostración](18_guia_de_uso.md#proyectos-de-demostración) (`seed-demo-projects`).
- **Una variable nueva** con valor por defecto (`PROJECTS_ENABLED`) y ninguna dependencia nueva.

Al pasar de `v1.1.0` a `v1.2.0` conviene saber que:

- **Tres migraciones** (`create_assets_tables`, `create_ticket_assets_table` y `add_asset_lifecycle_notices`): el paso 2 las aplica y no tocan los datos que ya tienes. Sin ellas fallan **Activos**, **Mi cuenta** y el detalle de los tickets.
- **El inventario empieza vacío.** Se llena a mano o de una vez con **Activos → Importar**. Para verlo con contenido, carga los [activos de demostración](18_guia_de_uso.md#activos-de-demostración) (`seed-demo-assets`).
- **Dos variables nuevas** con valor por defecto (`ASSET_REVIEW_TICKETS` y `ASSET_WARRANTY_NOTICE_DAYS`), que el Administrador cambia en **Administración → Activos**. No hace falta tocar tu `.env`.
- **Si importas equipos antiguos,** la siguiente pasada del planificador envía a Supervisores y Administradores un solo aviso con los que ya cumplieron su vida útil.
- **No hay dependencias nuevas.**

Al pasar de `v1.0.0` a `v1.1.0` conviene saber que:

- **Una migración** (`add_theme_preference_to_users`): el paso 2 añade a cada cuenta la elección del tema, con «Según el sistema» para todas. Con el equipo en claro, TicketNode se ve como siempre; con el equipo en oscuro, se abre en oscuro.
- **Cada persona elige su tema** en el menú de su nombre o en **Mi cuenta → Apariencia**. No hay que configurar nada ni cambiar el `.env`.
- **No hay dependencias ni variables nuevas.**

Al pasar de `v0.8.0` a `v0.9.0` conviene saber que:

- **El paso 1** actualiza `psycopg` y `tzdata` (la base de zonas horarias) e instala **Playwright**, que solo usan las pruebas en el navegador.
- **Una migración** (`replace_state_and_priority_colors_with_tones`): el paso 2 cambia el color guardado de cada estado y prioridad por su tono, el que ya se veía. La única diferencia visible es que «Nuevo» pasa a azul grisáceo para no confundirse con «Cerrado».
- **El navegador guarda los estilos y los scripts un año.** Cada URL lleva la huella de su archivo, así que al actualizar TicketNode el navegador pide los nuevos solo: no hace falta vaciar la caché.
- **Se aceptan más tipos de archivo** (WebP y comprimidos como `.zip`, `.7z` o `.rar`), siempre con la comprobación de su contenido. No hay que configurar nada: la pantalla **Administración → Archivos** los lista.
- **No hay más migraciones ni variables nuevas** en la versión: la de los tonos es la única.

Al pasar de `v0.7.0` a `v0.8.0` conviene saber que:

- **Todos tendrán que iniciar sesión una vez más.** La cookie de sesión cambió de nombre (antes se llamaba `session`, que delataba con qué está hecha la aplicación), así que las sesiones abiertas dejan de valer. No se pierde nada más.
- **En producción, la `SECRET_KEY` debe tener al menos 32 caracteres** y no se puede arrancar con `--debug`. Si la tuya es más corta, genera una nueva como se explica en [Variables de entorno](#2-generar-la-secret_key); en desarrollo solo verás un aviso en el log.
- **El planificador escribe su propio log**, `instance/logs/scheduler.log`, en lugar de `ticketnode.log`.
- **Una migración nueva** (`create_auth_events_table`, el registro de accesos): el paso 2 la aplica y no toca datos. La variable nueva `LOGIN_MAX_FAILED_PER_IP` tiene valor por defecto (20).
- **Una dependencia nueva,** `openpyxl` (la exportación a Excel): el paso 1 la instala.
- **Los [respaldos](#respaldos) necesitan `pg_dump`, `pg_restore` y `psql`,** que vienen con PostgreSQL. Si no están en el `PATH`, indica su carpeta en `PG_BIN_DIR`. Las variables nuevas (`BACKUPS_DIR`, `PG_BIN_DIR`, `SCHEDULER_HEARTBEAT_FILE` y `LOG_DIR`) son opcionales.
- **Administración → Estado del sistema** dirá que el planificador «no hay constancia de que se haya ejecutado» hasta su primera pasada con esta versión.
- **Una migración más** (`add_file_purge_date_to_attachments`, para la retención): el paso 2 la aplica; añade una columna vacía. Las políticas de retención empiezan apagadas, así que actualizar no borra nada.
- **Ninguna espera con la base es indefinida.** Una consulta, la espera de un dato bloqueado o una transacción inactiva tienen ahora un tiempo máximo, y si la base está saturada o no responde se ve «TicketNode no pudo atender tu solicitud a tiempo», en vez de una página que no termina de cargar. Las variables nuevas (`DATABASE_POOL_SIZE` y las demás `DATABASE_*` de la [tabla](#todas-las-variables)) tienen valor por defecto: no hace falta tocar tu `.env`.

Al pasar de `v0.6.0` a `v0.7.0` conviene saber que:

- Hay tres migraciones nuevas (la configuración, la base de conocimiento y la liberación de bloqueos): el paso 2 las aplica. No cambian datos que ya tengas.
- Las variables de entorno nuevas (`SLA_ENABLED`, `AUTO_CLOSE_ENABLED`, `LOCATION_REQUIRED`, `DUPLICATE_WINDOW_DAYS` y `DUPLICATE_MIN_WORDS`) tienen valor por defecto. Desde esta versión **todas las de plazos y límites son solo el valor inicial**: el Administrador las cambia desde **Administración**, y lo que guarda manda sobre el `.env`.
- Para ver la base de conocimiento con contenido, carga los [artículos de demostración](18_guia_de_uso.md#artículos-de-demostración) (`seed-demo-articles`).

Al pasar de `v0.3.0` a `v0.4.0` conviene saber que:

- Las variables de entorno nuevas (`UPLOAD_MAX_BYTES`, `UPLOAD_MAX_FILES_PER_TICKET`, `UPLOADS_DIR`, `COMMENT_EDIT_WINDOW_MINUTES`, `REOPEN_WINDOW_DAYS`, `EDIT_LOCK_TTL_SECONDS` y `EDIT_LOCK_HEARTBEAT_SECONDS`) tienen valor por defecto, así que no hace falta tocar tu `.env`. Están descritas en la [tabla de variables](#todas-las-variables).
- Los eventos que ya tenía el historial se conservan y siguen siendo visibles para el Solicitante, como antes.
- Los datos de demostración no modifican lo que ya cargaste. Para ver los grupos de ejemplo, ejecuta `seed-demo` de nuevo (no duplica a nadie). `seed-demo-tickets` crea solo los tickets que falten, y los que ya tenías conservan su contenido: para verlos con las historias nuevas hay que recrear la base de desarrollo, como se explica en el [recorrido de prueba](18_guia_de_uso.md#tener-tickets-con-los-que-probar).

---

## Comandos principales

```bash
# Ejecutar aplicación
python -m flask --app src.ticketnode run --debug

# Aplicar migraciones
python -m flask --app src.ticketnode db upgrade

# Consultar migración actual
python -m flask --app src.ticketnode db current

# Verificar cambios pendientes de esquema
python -m flask --app src.ticketnode db check

# Cargar roles
python -m flask --app src.ticketnode seed-roles

# Cargar catálogos iniciales (estados, prioridades, categoría de respaldo, motivos de cierre y de espera)
python -m flask --app src.ticketnode seed-catalogs

# Crear Administrador inicial
python -m flask --app src.ticketnode create-admin

# Cargar datos de demostración (opcional)
python -m flask --app src.ticketnode seed-demo

# Cargar tickets de demostración (opcional; requiere seed-demo; crea las categorías y ubicaciones de la demo)
python -m flask --app src.ticketnode seed-demo-tickets

# Cargar notificaciones de ejemplo (opcional; requiere tickets visibles; --username para una cuenta concreta)
python -m flask --app src.ticketnode seed-demo-notifications

# Cargar artículos de ejemplo en la base de conocimiento (opcional; requiere seed-demo y seed-catalogs)
python -m flask --app src.ticketnode seed-demo-articles

# Cargar equipos de ejemplo (opcional; requiere seed-demo; con seed-demo-tickets, los une a sus tickets)
python -m flask --app src.ticketnode seed-demo-assets

# Cargar proyectos de ejemplo (opcional; requiere seed-demo; con los tickets y equipos de demostración, los une)
python -m flask --app src.ticketnode seed-demo-projects

# Cargar ausencias de ejemplo (opcional; requiere seed-demo)
python -m flask --app src.ticketnode seed-demo-absences

# Ver el SLA de un ticket (estado, consumo, vencimiento y períodos) y calcular el de los tickets que no lo tienen
python -m flask --app src.ticketnode sla-status 12
python -m flask --app src.ticketnode sla-rebuild

# Ejecutar el planificador: avisos de SLA y cierre automático (en otra terminal; --once = una pasada)
python -m flask --app src.ticketnode run-scheduler

# Crear un respaldo de la base y los adjuntos, comprobarlo (el más reciente o uno por nombre) y listarlos
python -m flask --app src.ticketnode backup-create
python -m flask --app src.ticketnode backup-verify
python -m flask --app src.ticketnode backup-list

# Restaurar un respaldo (reemplaza la base y los adjuntos; detén antes TicketNode y el planificador)
python -m flask --app src.ticketnode backup-restore NOMBRE

# Ver rutas
python -m flask --app src.ticketnode routes

# Ejecutar solo las pruebas de lo que cambió respecto de main
python -m pytest --changed -n 6

# Ejecutar la suite completa en paralelo
python -m pytest -n 6

# Ejecutar solo un área (por ejemplo, SLA) o los tests sin base de datos
python -m pytest -m sla
python -m pytest -m unit

# Ejecutar Ruff
ruff check src/ticketnode tests scripts
```

---

## Solución de problemas

| Síntoma | Causa probable | Qué hacer |
| --- | --- | --- |
| `Falta configuración obligatoria: SECRET_KEY` (o `SQLALCHEMY_DATABASE_URI`) | `.env` no existe, no está en la raíz del proyecto o tiene la variable vacía. `SQLALCHEMY_DATABASE_URI` se toma de `DATABASE_URL`. | Comprueba que `.env` está junto a `README.md` y que `SECRET_KEY` y `DATABASE_URL` tienen valor. |
| `SECRET_KEY tiene el valor de ejemplo` | Copiaste en `.env` el texto de ejemplo de esta guía en lugar de una clave. | Genera una con `python -c "import secrets; print(secrets.token_hex(32))"` y pégala en `SECRET_KEY`. |
| `En producción SECRET_KEY debe tener al menos 32 caracteres` | Con `APP_ENV=production` la clave es demasiado corta para firmar sesiones con seguridad. | Genera una nueva con el mismo comando (da 64 caracteres). Todos tendrán que iniciar sesión otra vez. |
| `El modo depuración no se puede usar en producción` | Arrancaste con `--debug` o `FLASK_DEBUG=1` y `APP_ENV=production`. | Quita `--debug` y `FLASK_DEBUG`. El depurador solo es para desarrollo. |
| `Connection refused`, `connection failed` o "se rechazó la conexión" | PostgreSQL no está en ejecución, o escucha en otro puerto. | Inicia el servicio (en Windows: **Servicios** → `postgresql-x64-18`, donde el número es la versión → **Iniciar**) y revisa el puerto de `DATABASE_URL`. |
| `password authentication failed for user "ticketnode_app"` | La contraseña de `DATABASE_URL` no es la del rol, o tiene símbolos sin codificar. | Revísala (ver [Variables de entorno](#variables-de-entorno)) o cámbiala con `ALTER ROLE ticketnode_app WITH PASSWORD 'nueva';` desde la consola de PostgreSQL. |
| `database "ticketnode_dev" does not exist` | La base no se creó, o el nombre al final de la dirección no coincide. | Créala como se explica en [Configuración de PostgreSQL](#configuración-de-postgresql). |
| `permission denied for schema public` al migrar | La base no pertenece a `ticketnode_app`. | Desde la consola de PostgreSQL: `ALTER DATABASE ticketnode_dev OWNER TO ticketnode_app;` |
| `relation "usuarios" does not exist` (o "no existe la relación") | Faltan las migraciones. | Ejecuta `python -m flask --app src.ticketnode db upgrade`. |
| `ModuleNotFoundError: No module named 'flask'` | El entorno virtual no está activo o no se instalaron las dependencias. | Actívalo (ver [Instalación](#instalación)) y ejecuta `python -m pip install -r requirements-dev.txt`. |
| `Could not import 'src.ticketnode'` o `No module named 'src'` | Estás fuera de la raíz del proyecto. | Entra con `cd` en la carpeta que contiene `src/` y `README.md`. |
| PowerShell: "la ejecución de scripts está deshabilitada en este sistema" | Política de ejecución de PowerShell. | Mira el paso 2 de la [Instalación](#instalación). |
| `psql` no se reconoce | La carpeta `bin` de PostgreSQL no está en el `PATH`. | Usa **SQL Shell (psql)** desde el menú Inicio o pgAdmin, o añade esa carpeta al `PATH`. |
| `create-admin`: "No existe el rol ADMINISTRADOR. Ejecuta primero el comando seed-roles." | Se saltó el paso 2 de la preparación. | Ejecuta `seed-roles` y vuelve a intentarlo. |
| `seed-demo-tickets`: "Faltan usuarios de demostración... Ejecuta primero seed-demo." | Todavía no cargaste el equipo de demostración. | Ejecuta `seed-demo` y vuelve a intentarlo. No se cargó ningún ticket. |
| `seed-demo-tickets`: "Faltan los catálogos iniciales. Ejecuta primero seed-catalogs." o "Faltan las transiciones de estado..." | Se saltó el paso 3 de la preparación, o los catálogos se cargaron antes de que existieran las transiciones entre estados. | Ejecuta `seed-catalogs` (no duplica nada) y vuelve a intentarlo. |
| **Administración → SLA** muestra «Sin definir» en las prioridades | Cargaste los catálogos antes de que existieran los objetivos de SLA (`v0.5.0`, entrega 3). | Ejecuta `seed-catalogs`: crea los objetivos que faltan (`políticas de SLA: 4`) y no pisa nada. También puedes definirlos a mano con **Definir**. |
| `seed-demo-tickets`: "Hay transiciones deshabilitadas que la demostración necesita..." | Un Administrador deshabilitó una transición que los tickets de demostración recorren. | Habilítala en **Administración → Estados y transiciones** y vuelve a intentarlo. No se cargó ningún ticket. |
| La campana no muestra número y **Notificaciones** está vacío | Los avisos aparecen cuando pasa algo en un ticket (asignarlo, cambiar su estado, comentar), y crear un ticket no avisa a nadie: una instalación nueva no tiene ninguno. | Para ver el centro funcionando, ejecuta `python -m flask --app src.ticketnode seed-demo-notifications --username TU_USUARIO` (necesita tickets que esa cuenta pueda ver, por ejemplo los de `seed-demo-tickets`). |
| `seed-demo-notifications`: "No existe el usuario: ..." o "Faltan los usuarios de demostración..." | El usuario de `--username` está mal escrito, o ejecutaste el comando sin opciones y falta `seed-demo`. | Revisa el nombre de usuario, o ejecuta antes `seed-demo`. |
| `seed-demo-tickets` termina con `Aviso: Categoría «...» no encontrada` (o `Ubicación`) | Esa categoría o ubicación existe, pero está desactivada (el comando no la crea de nuevo ni la reactiva). | Los tickets se cargaron igual, con `Sin clasificar` o sin ubicación. Para corregirlo, reactiva el valor en **Administración** y recrea la base de desarrollo, o edita esos tickets a mano. |
| `seed-demo-tickets` dice "Creados: 0. Actualizados (ya existían): 108" | Ya los habías cargado: el comando no duplica, solo refresca sus fechas respecto de hoy. | Es lo esperado. |
| `create-admin`: "Ya existe un usuario con rol ADMINISTRADOR." | El comando solo crea el Administrador inicial. | Entra con esa cuenta; los demás usuarios se crean en **Administración → Usuarios**. |
| `create-admin`: "Username: Usa solo letras minúsculas..." (o `Email: ...`) | El username o el correo no cumplen las reglas de la pantalla de alta. | Vuelve a ejecutarlo con un username de 3 a 50 caracteres (letras minúsculas, números, `.`, `-` y `_`) y un correo con forma `algo@dominio.tld`. No se creó nada. |
| "Hubo demasiados intentos fallidos desde este equipo" | Desde esa IP se alcanzó el límite de intentos fallidos (`LOGIN_MAX_FAILED_PER_IP`, 20 por defecto) dentro del tiempo de bloqueo. | Espera ese tiempo (`LOGIN_LOCK_MINUTES`). Si todas las personas usan TicketNode desde el mismo equipo, puedes desactivar el límite con 0 en **Administración → Seguridad y sesión**. |
| Tras actualizar a `v0.8.0` todos vuelven a ver el login | La cookie de sesión cambió de nombre, así que las sesiones anteriores dejan de valer. | Es esperado y ocurre una sola vez: inicia sesión de nuevo. |
| Siempre aparece "Usuario o contraseña incorrectos." aunque los datos sean correctos | Tras 5 intentos fallidos la cuenta se bloquea 15 minutos, y el mensaje es el mismo a propósito para no revelar nada. | Espera esos 15 minutos (`LOGIN_LOCK_MINUTES`). Si es otra persona, un Administrador puede restablecerle la contraseña y eso levanta el bloqueo. |
| "Tu sesión expiró. Inicia sesión nuevamente." | Pasaron 30 minutos sin actividad o 8 horas desde que iniciaste sesión. | Es el comportamiento esperado; se ajusta con `SESSION_IDLE_MINUTES` y `SESSION_MAX_HOURS`. |
| Inicias sesión y vuelves a ver el login | Con `SESSION_COOKIE_SECURE=true` y HTTP, algunos navegadores no guardan la cookie de sesión. | En local usa `SESSION_COOKIE_SECURE=false` y reinicia TicketNode. |
| «Tu sesión se cerró porque cambió el navegador o la conexión desde la que entraste.» (por ejemplo, al activar o desactivar el modo celular en las herramientas de desarrollo del navegador **después** de iniciar sesión) | La sesión queda atada al navegador que inició sesión (`session_protection = "strong"`). Emular un celular cambia el User-Agent, así que para TicketNode es otro navegador y descarta la sesión; lo mismo pasa si cambia la IP. Es lo que impide usar una cookie robada desde otro equipo. | Activa primero el modo celular y después inicia sesión: así se puede recorrer toda la aplicación. Al volver al modo de escritorio pasa lo mismo. |
| En **Crear ticket** solo aparece `Sin clasificar` como categoría | Todavía no se crearon categorías. | **Administración → Categorías → Nueva categoría** (ver [Configurar categorías y ubicaciones](18_guia_de_uso.md#configurar-categorías-y-ubicaciones)). |
| Las fechas aparecen en hora UTC | `APP_TIMEZONE` no es un nombre de zona válido. | Usa un nombre IANA, como `America/Santiago`, y reinicia TicketNode. |
| El puerto 5000 está ocupado | Otro programa lo usa (en macOS, AirPlay). | Añade `--port 5001` al comando de arranque. |
| «TicketNode no pudo atender tu solicitud a tiempo. Espera unos segundos e inténtalo de nuevo.» | La base de datos no respondió a tiempo: está saturada, otra operación retenía un dato demasiado tiempo o PostgreSQL está detenido. El log (`ticketnode.log`) anota cuál fue, sin datos. | Reintenta. Si se repite, comprueba que PostgreSQL esté en marcha (**Estado del sistema** o `/health`). Los tiempos máximos están en las variables `DATABASE_*`. |
| «Hay otras exportaciones en curso. Inténtalo de nuevo en unos segundos.» | Ya hay dos exportaciones a la vez: es el máximo, para que una exportación grande no deje sin atender al resto. | Espera unos segundos y vuelve a pulsar el botón. |
| Tests: "Falta TEST_DATABASE_URL para ejecutar los tests." | `.env` no define `TEST_DATABASE_URL`. | Defínela apuntando a `ticketnode_test`. |
| Tests: "Los tests solo pueden ejecutarse sobre ticketnode_test." | `TEST_DATABASE_URL` apunta a otra base. | Corrígela. La protección es intencional: protege `ticketnode_dev`. |
| Tests que fallan al azar con tablas que "no existen" | Hay dos ejecuciones de `pytest` a la vez sobre `ticketnode_test`. | Ejecuta una sola cada vez: comparten la misma base y, al terminar, cada una elimina el esquema que usa. |
| Tests: `unrecognized arguments: -n` | No está instalado `pytest-xdist` (entorno anterior a esta versión). | Ejecuta `python -m pip install -r requirements-dev.txt`, o corre la suite en serie sin `-n`. |
| `backup-create`: «No se encontró pg_dump» | Las herramientas de cliente de PostgreSQL no están en el `PATH`. | Define `PG_BIN_DIR` con su carpeta (en Windows, `C:\Program Files\PostgreSQL\18\bin`, con tu versión). |
| `backup-create`: «pg_dump falló: ... server version mismatch» (o «versión del servidor no coincide») | El `pg_dump` del `PATH` es más antiguo que el servidor. | Apunta `PG_BIN_DIR` a la carpeta `bin` de la misma versión que el servidor. |
| `backup-create`: «Ya hay un respaldo en curso de esta base de datos.» | Otro `backup-create` está trabajando (quizá uno programado). | Espera a que termine. No se creó nada. |
| `backup-verify`: «La firma no corresponde a esta instalación» | Se cambió la `SECRET_KEY` después de crear el respaldo, viene de otra instalación o alguien modificó su manifiesto. | Si sabes de dónde viene (por ejemplo, de antes de cambiar la clave), está bien guardarlo; si no, no lo restaures. |
| `backup-restore`: «Hay N conexiones más a la base de datos» | TicketNode, el planificador u otro programa (pgAdmin) siguen conectados. | Detenlos y vuelve a intentarlo. Si sabes de qué son, `--ignore-connections`. No se restauró nada. |
| `backup-restore`: «...que este código no conoce» | El respaldo es de una versión más nueva de TicketNode. | Actualiza el código (`git pull`) a esa versión o una posterior y vuelve a intentarlo. |
| `backup-restore`: «No se pudo crear el respaldo de lo actual» | `pg_dump` no puede leer la base actual (dañada, o le faltan tablas). | Si de verdad no hay nada que conservar, repite con `--skip-safety-backup`. |
| `backup-restore` termina con «...El respaldo es de una versión anterior» | El respaldo es de una versión anterior del esquema. | Ejecuta `python -m flask --app src.ticketnode db upgrade` antes de volver a iniciar TicketNode. |
| **Estado del sistema**: el planificador «parece detenido» | `run-scheduler` no está en marcha (o la tarea programada no corre). | Ábrelo como se explica en [Ejecutar el planificador](#ejecutar-el-planificador). |
| `backup-list` señala «Restos de respaldos interrumpidos» | Un `backup-create` se cortó a la mitad (se apagó el equipo, se cerró la terminal). | Borra esas carpetas `.tmp-respaldo-*` y crea un respaldo nuevo. |
| Tests: «El módulo de tests ... no pertenece a ningún área» | Se añadió un archivo `tests/test_*.py` sin registrarlo. | Añádelo a `AREAS` en `tests/areas.py`. |

---

## Rutas actuales

Rutas registradas actualmente:

```text
GET       /
GET POST  /login
POST      /logout
GET       /dashboard
GET       /help
GET       /search
GET POST  /account
GET POST  /account/password
POST      /account/theme
POST      /account/shortcuts
GET       /admin
GET       /users
GET POST  /users/new
GET POST  /users/import
GET       /users/import/template
GET       /users/<id>
GET POST  /users/<id>/edit
GET POST  /users/<id>/role
GET POST  /users/<id>/deactivate
GET POST  /users/<id>/activate
GET POST  /users/<id>/reset-password
GET       /admin/categories
GET POST  /admin/categories/new
GET POST  /admin/categories/<id>/edit
GET POST  /admin/categories/<id>/deactivate
GET POST  /admin/categories/<id>/activate
GET       /admin/priorities
GET POST  /admin/priority-matrix
GET       /admin/request-forms
GET POST  /admin/request-forms/new
GET POST  /admin/request-forms/<id>/edit
POST      /admin/request-forms/<id>/switch
GET POST  /admin/priorities/<id>/edit
GET POST  /admin/priorities/<id>/deactivate
GET POST  /admin/priorities/<id>/activate
GET       /admin/locations
GET POST  /admin/locations/new
GET POST  /admin/locations/<id>/edit
GET POST  /admin/locations/<id>/deactivate
GET POST  /admin/locations/<id>/activate
GET       /admin/wait-reasons
GET POST  /admin/wait-reasons/new
GET POST  /admin/wait-reasons/<id>/edit
GET POST  /admin/wait-reasons/<id>/deactivate
GET POST  /admin/wait-reasons/<id>/activate
GET       /admin/project-types
GET POST  /admin/project-types/new
GET POST  /admin/project-types/<id>/edit
GET POST  /admin/project-types/<id>/deactivate
GET POST  /admin/project-types/<id>/activate
GET       /admin/task-types
GET POST  /admin/task-types/new
GET POST  /admin/task-types/<id>/edit
GET POST  /admin/task-types/<id>/deactivate
GET POST  /admin/task-types/<id>/activate
GET       /admin/states
GET POST  /admin/states/<id>/edit
GET POST  /admin/transitions/<id>/deactivate
GET POST  /admin/transitions/<id>/activate
GET       /admin/sla
GET POST  /admin/sla/calendar
GET POST  /admin/sla/priorities/<id>/edit
GET POST  /admin/sla/priorities/<id>/deactivate
GET POST  /admin/sla/priorities/<id>/activate
GET POST  /admin/sla/activate
GET POST  /admin/sla/deactivate
GET POST  /admin/settings/<grupo>
POST      /admin/settings/<grupo>/reset/<variable>
GET POST  /admin/notifications
GET       /admin/help
GET POST  /admin/help/<topic>/new
GET POST  /admin/help/<topic>/<item>/edit
POST      /admin/help/<topic>/<item>/<accion>
GET       /admin/help/<topic>/<item>/versions
POST      /admin/help/<topic>/<item>/versions/<version>/restore
GET       /admin/audit
GET       /absences
GET POST  /absences/new
GET POST  /absences/<id>/edit
GET POST  /absences/<id>/cancel
GET       /assets
GET POST  /assets/new
GET POST  /assets/import
GET       /assets/import/template
GET       /assets/export
GET       /assets/<id>
GET POST  /assets/<id>/edit
POST      /assets/<id>/assign
GET POST  /assets/<id>/return
GET POST  /assets/<id>/retire
GET POST  /assets/<id>/restore
GET       /projects
GET POST  /projects/new
GET       /projects/templates
GET       /projects/templates/<id>
GET POST  /projects/templates/<id>/edit
POST      /projects/templates/<id>/archive
POST      /projects/templates/<id>/restore
GET       /projects/<id>
GET POST  /projects/<id>/edit
GET POST  /projects/<id>/status/<accion>
GET POST  /projects/<id>/archive
GET POST  /projects/<id>/unarchive
GET POST  /projects/<id>/delete
POST      /projects/<id>/favorite
GET       /projects/<id>/settings
POST      /projects/<id>/members/add
POST      /projects/<id>/members/<member_id>/role
GET POST  /projects/<id>/members/<member_id>/remove
GET POST  /projects/<id>/states/new
GET POST  /projects/<id>/states/<state_id>/edit
POST      /projects/<id>/states/<state_id>/move
GET POST  /projects/<id>/states/<state_id>/deactivate
POST      /projects/<id>/states/<state_id>/activate
GET POST  /projects/<id>/labels/new
GET POST  /projects/<id>/labels/<label_id>/edit
GET POST  /projects/<id>/labels/<label_id>/archive
POST      /projects/<id>/labels/<label_id>/restore
GET POST  /projects/<id>/fields/new
GET POST  /projects/<id>/fields/<field_id>/edit
POST      /projects/<id>/fields/<field_id>/move
GET POST  /projects/<id>/fields/<field_id>/archive
POST      /projects/<id>/fields/<field_id>/restore
GET POST  /projects/<id>/views/new
GET POST  /projects/<id>/views/<view_id>/edit
POST      /projects/<id>/views/<view_id>/update
GET POST  /projects/<id>/views/<view_id>/delete
GET       /projects/<id>/documents
GET POST  /projects/<id>/documents/new
GET       /projects/<id>/documents/<number>
GET POST  /projects/<id>/documents/<number>/edit
GET POST  /projects/<id>/documents/<number>/archive
GET POST  /projects/<id>/documents/<number>/restore
GET       /projects/<id>/documents/<number>/download
GET       /projects/<id>/documents/<number>/versions/<version>
GET POST  /projects/<id>/documents/<number>/versions/<version>/recover
GET       /projects/<id>/automation
GET POST  /projects/<id>/rules/new
GET       /projects/<id>/rules/<rule_id>
GET POST  /projects/<id>/rules/<rule_id>/edit
POST      /projects/<id>/rules/<rule_id>/switch
GET POST  /projects/<id>/rules/<rule_id>/remove
GET POST  /projects/<id>/recurring/new
GET POST  /projects/<id>/recurring/<item_id>/edit
POST      /projects/<id>/recurring/<item_id>/switch
GET POST  /projects/<id>/recurring/<item_id>/remove
GET       /projects/<id>/raid
GET POST  /projects/<id>/raid/new
GET       /projects/<id>/raid/<number>
GET POST  /projects/<id>/raid/<number>/edit
GET POST  /projects/<id>/raid/<number>/close
GET POST  /projects/<id>/raid/<number>/reopen
GET       /projects/<id>/files
POST      /projects/<id>/files/add
GET       /projects/<id>/files/archive
GET       /projects/<id>/files/<file_id>/download
GET       /projects/<id>/files/<file_id>/preview
GET POST  /projects/<id>/files/<file_id>/delete
GET       /projects/<id>/history
GET       /projects/<id>/backlog
GET POST  /projects/<id>/sprints/new
GET       /projects/<id>/sprints/<number>
GET POST  /projects/<id>/sprints/<number>/edit
GET POST  /projects/<id>/sprints/<number>/start
GET POST  /projects/<id>/sprints/<number>/close
GET POST  /projects/<id>/sprints/<number>/discard
GET       /projects/<id>/metrics
GET       /projects/<id>/flow
GET       /projects/<id>/releases
GET POST  /projects/<id>/releases/new
GET       /projects/<id>/releases/<number>
GET POST  /projects/<id>/releases/<number>/edit
GET POST  /projects/<id>/releases/<number>/notes
GET POST  /projects/<id>/releases/<number>/notes/reset
GET       /projects/<id>/releases/<number>/notes/download
GET POST  /projects/<id>/releases/<number>/publish
GET POST  /projects/<id>/releases/<number>/discard
GET       /projects/<id>/triage
POST      /projects/<id>/triage/open
GET POST  /projects/<id>/triage/<report_id>/accept
GET POST  /projects/<id>/triage/<report_id>/join
GET POST  /projects/<id>/triage/<report_id>/reject
GET       /projects/portfolios
GET POST  /projects/portfolios/new
GET       /projects/portfolios/<portfolio_id>
GET POST  /projects/portfolios/<portfolio_id>/edit
POST      /projects/portfolios/<portfolio_id>/archive
POST      /projects/portfolios/<portfolio_id>/restore
GET       /projects/overview
GET       /projects/export
GET       /projects/<id>/updates
GET POST  /projects/<id>/updates/new
GET       /projects/<id>/report
GET       /projects/<id>/export
GET       /projects/<id>/list
GET       /projects/<id>/board
GET       /projects/<id>/table
GET       /projects/<id>/gantt
GET POST  /projects/<id>/baselines/new
GET POST  /projects/<id>/reschedule
GET POST  /projects/<id>/template
GET POST  /projects/<id>/tasks/new
GET POST  /projects/<id>/tasks/from-assets
GET POST  /projects/<id>/tasks/bulk/<field>
GET       /projects/<id>/news
GET       /tasks/<id>
GET POST  /tasks/<id>/edit
GET POST  /tasks/<id>/fields/<field>
POST      /tasks/<id>/backlog
POST      /tasks/<id>/undo
GET       /tasks/<id>/panel
GET       /tasks/<id>/news
GET POST  /tasks/<id>/block
POST      /tasks/<id>/unblock
POST      /tasks/<id>/follow
POST      /tasks/<id>/steps/add
POST      /tasks/<id>/steps/<step_id>/toggle
POST      /tasks/<id>/steps/<step_id>/remove
POST      /tasks/<id>/comments
GET POST  /tasks/<id>/comments/<comment_id>/edit
GET POST  /tasks/<id>/comments/<comment_id>/delete
POST      /tasks/<id>/files
GET       /tasks/<id>/links
POST      /tasks/<id>/links/<kind>/add
GET POST  /tasks/<id>/links/<kind>/<link_id>/remove
POST      /tasks/<id>/dependencies/add
GET POST  /tasks/<id>/dependencies/<dependency_id>/edit
GET POST  /tasks/<id>/dependencies/<dependency_id>/remove
GET       /my-tasks
GET       /calendar
POST      /calendar/layers
GET       /reports
GET       /reports/export
GET       /reports/assets
GET       /reports/assets/export
GET       /reports/projects
GET       /reports/projects/export
GET       /tickets/export
GET       /admin/audit/export
GET       /admin/backups
GET       /admin/system
GET       /knowledge
GET       /knowledge/<id>
GET       /knowledge/manage
GET       /knowledge/suggest
GET POST  /knowledge/new
GET POST  /knowledge/<id>/edit
GET POST  /knowledge/<id>/actions/<accion>
GET       /knowledge/<id>/versions
GET       /knowledge/<id>/versions/<version>
GET POST  /knowledge/<id>/versions/<version>/restore
GET       /tickets/<id>/knowledge
POST      /tickets/<id>/knowledge/add
GET POST  /tickets/<id>/knowledge/<link_id>/remove
GET       /tickets/<id>/assets
POST      /tickets/<id>/assets/add
GET POST  /tickets/<id>/assets/<link_id>/remove
GET POST  /tickets/<id>/tasks/new
GET POST  /tickets/<id>/tasks/<task_id>/edit
POST      /tickets/<id>/tasks/<task_id>/done
GET POST  /tickets/<id>/tasks/<task_id>/remove
GET       /tickets/<id>/project-tasks
POST      /tickets/<id>/project-tasks/add
GET       /tickets/<id>/project-tasks/new
GET POST  /tickets/<id>/bugs/new
GET POST  /tickets/<id>/project-tasks/<link_id>/remove
GET POST  /tickets/<id>/lock/revoke
GET       /recurring-tickets
GET POST  /recurring-tickets/new
GET POST  /recurring-tickets/<id>/edit
POST      /recurring-tickets/<id>/switch
GET POST  /recurring-tickets/<id>/remove
GET       /admin/rules
GET POST  /admin/rules/new
GET       /admin/rules/<id>
GET POST  /admin/rules/<id>/edit
POST      /admin/rules/<id>/switch
GET POST  /admin/rules/<id>/remove
GET       /replies
GET POST  /replies/new
GET POST  /replies/<id>/edit
GET POST  /replies/<id>/deactivate
GET POST  /replies/<id>/activate
GET       /groups
GET POST  /groups/new
GET       /groups/<id>
GET       /groups/<id>/shifts
GET POST  /groups/<id>/shifts/new
GET POST  /groups/<id>/shifts/<id>/edit
GET POST  /groups/<id>/shifts/<id>/remove
POST      /groups/<id>/shifts/<id>/replacements/add
POST      /groups/<id>/shifts/<id>/replacements/<id>/remove
GET POST  /groups/<id>/edit
GET POST  /groups/<id>/deactivate
GET POST  /groups/<id>/activate
POST      /groups/<id>/members/add
GET POST  /groups/<id>/members/<membership_id>/remove
POST      /groups/<id>/supervisors/add
GET POST  /groups/<id>/supervisors/<designation_id>/remove
GET       /tickets
GET POST  /tickets/new
GET       /tickets/<public_id>
GET POST  /tickets/<public_id>/edit
GET POST  /tickets/<public_id>/priority
GET POST  /tickets/<public_id>/status/<action_slug>
POST      /tickets/<public_id>/assign-me
POST      /tickets/<public_id>/unassign-me
GET       /tickets/<public_id>/assignment
POST      /tickets/<public_id>/assignment/technicians/add
POST      /tickets/<public_id>/assignment/technicians/<assignment_id>/remove
POST      /tickets/<public_id>/assignment/group
GET POST  /tickets/<public_id>/escalate
GET POST  /tickets/<public_id>/major-incident
POST      /tickets/<public_id>/major-incident/retire
POST      /tickets/<public_id>/major-incident/resolve
POST      /tickets/<public_id>/follow
POST      /tickets/bulk
POST      /tickets/bulk/apply
GET       /tickets/<public_id>/time
POST      /tickets/<public_id>/time/add
POST      /tickets/<public_id>/time/<id>/void
GET       /tickets/<public_id>/requesters
POST      /tickets/<public_id>/requesters/add
GET POST  /tickets/<public_id>/requesters/<participation_id>/remove
POST      /tickets/<public_id>/comments
GET POST  /tickets/<public_id>/comments/<comment_id>/edit
GET POST  /tickets/<public_id>/comments/<comment_id>/delete
POST      /tickets/<public_id>/attachments
GET       /tickets/<public_id>/attachments/<attachment_id>/download
GET       /tickets/<public_id>/attachments/<attachment_id>/preview
GET       /tickets/<public_id>/attachments/archive
GET POST  /tickets/<public_id>/attachments/<attachment_id>/delete
GET       /tickets/<public_id>/relations
POST      /tickets/<public_id>/relations/add
GET POST  /tickets/<public_id>/relations/<relation_id>/remove
GET POST  /tickets/<public_id>/duplicate
POST      /tickets/<public_id>/lock/renew
GET       /tickets/<public_id>/news
GET, POST /tickets/views/new
GET, POST /tickets/views/<view_id>/edit
POST      /tickets/views/<view_id>/update
GET, POST /tickets/views/<view_id>/delete
POST      /tickets/<public_id>/lock/release
GET       /workload
GET       /workload/weekly
GET       /workload/people/<person_id>
GET       /reassign
POST      /reassign/review
POST      /reassign/confirm
GET       /notifications
POST      /notifications/<id>/read
POST      /notifications/<id>/open
POST      /notifications/read-all
GET       /notifications/unread-count
GET       /health
```

`/dashboard`, `/tickets` (y todas sus rutas), `/notifications` (y todas sus rutas) y `/account/password` requieren una sesión autenticada. Cada persona ve solo sus notificaciones: la de otra responde 404. `/admin` (incluidas las pantallas de catálogos y de estados y transiciones) y todas las rutas `/users` requieren el rol Administrador; `/groups`, el rol Administrador o Supervisor.

El detalle de un ticket (`/tickets/<public_id>`) lo ve el personal en todos los casos, y el Solicitante solo si creó el ticket o es su solicitante. Si no tiene acceso, la respuesta es un **404** idéntica a la de un ticket inexistente: los números son correlativos y un 403 permitiría descubrir cuáles existen. Las rutas de edición, de prioridad y de solicitantes son solo del personal: quien ve el ticket pero no puede usarlas recibe un **403**. En los comentarios, una nota interna que el usuario no puede ver responde **404** (como si no existiera) y editar o eliminar un comentario ajeno, o uno propio fuera del plazo, responde **403**. Un test recorre todo el mapa de rutas y comprueba estas reglas por rol, así que una ruta nueva queda cubierta sin tocarlo.

Si el usuario tiene una contraseña temporal pendiente de cambio, el sistema solo le permite acceder a `/account/password` y cerrar sesión hasta que la cambie.

`/dashboard` muestra un resumen distinto según el rol (el Solicitante, el del personal con «Mi trabajo» para el Técnico y un bloque más para el Administrador). `/workload` es solo del personal; en `/workload/weekly` y `/workload/people/<person_id>` cada persona ve su carga, Supervisión la de su equipo y el Administrador la de todos (la de otra persona responde 404). `/reassign`, `/projects/overview` y crear o cambiar un portafolio son solo del Supervisor y el Administrador: los demás roles reciben un 403. Un Técnico ve un portafolio en uso si ya puede ver alguno de sus proyectos; los demás responden 404.

---

## Health check

TicketNode dispone de:

```text
GET /health
```

Cuando la aplicación y PostgreSQL se encuentran disponibles:

```json
{
  "application": "ok",
  "database": "ok",
  "status": "ok"
}
```

con respuesta HTTP:

```text
200 OK
```

Si PostgreSQL no se encuentra disponible, el endpoint responde de manera controlada:

```json
{
  "application": "ok",
  "database": "unavailable",
  "status": "degraded"
}
```

con:

```text
503 Service Unavailable
```

Los detalles técnicos del fallo no se exponen en la respuesta pública.

---

## Autenticación y seguridad actual

La seguridad no es una capa que se añadió al final: cada entrega la revisa, y las defensas importantes tienen una prueba automática que falla si alguien las debilita.

**Identidad y contraseñas**

- Inicio de sesión con `username` y contraseña. Sin registro público, sin recuperación por correo (TicketNode es local) y sin «recordarme».
- Contraseñas guardadas con **Argon2id** (64 MiB y 3 pasadas, por encima del mínimo que recomienda OWASP; una prueba impide bajarlos). Si los parámetros cambian, el hash se recalcula al iniciar sesión.
- Política de contraseñas única (largo mínimo configurable, 12 por defecto) para el alta, el cambio propio, el restablecimiento y `create-admin`.
- **Bloqueo temporal** tras 5 intentos fallidos (15 minutos, configurables). La fila del usuario se bloquea en la base de datos durante cada intento: ni siquiera muchos intentos enviados en paralelo consiguen más oportunidades de las permitidas.
- **Límite por equipo:** tras 20 intentos fallidos desde una misma IP, en cualquier cuenta (configurable, 0 lo apaga), ese equipo no puede seguir probando durante el tiempo de bloqueo. Frena a quien prueba pocas contraseñas en muchas cuentas.
- **Registro de accesos:** cada intento de entrar y cada salida queda en `eventos_autenticacion`, con su causa interna, la IP y el navegador, nunca con la contraseña. Cada persona ve en «Mi cuenta» los últimos accesos de su cuenta.
- **El mensaje de error no delata nada:** es el mismo para un usuario inexistente, inactivo, bloqueado o con la contraseña equivocada, y el **tiempo de respuesta** también (los caminos sin cuenta que verificar gastan una verificación de relleno).
- Las contraseñas temporales se muestran una sola vez y obligan a cambiarlas al entrar.

**Sesión**

- Cookie `HttpOnly`, `SameSite=Lax` y `Secure` por HTTPS, con un nombre que no delata el framework (`ticketnode_session`; por HTTPS, `__Host-ticketnode_session`, que el navegador solo acepta segura y sin dominio).
- Límite de inactividad (30 minutos) y de duración (8 horas). La consulta automática de la campana no cuenta como actividad.
- El inicio y el cierre de sesión vacían la sesión entera.
- Cambiar el rol, desactivar una cuenta o cambiar la contraseña invalida al instante todas sus sesiones (`token_version`).

**Cada petición**

- **Autorización en el servidor**, nunca solo ocultando botones (`security/authorization.py`). Quién ve qué se decide en la consulta SQL, y cada condición SQL tiene su equivalente en Python con una prueba que compara los dos.
- Un ticket que no puedes ver responde **404**, igual que uno que no existe: así no se puede descubrir qué números existen.
- **CSRF** en todo lo que cambia algo.
- **Cabeceras de seguridad en todas las respuestas** (`security/headers.py`):
  - una política de contenido (CSP) que solo permite lo que sirve TicketNode, sin JavaScript ni estilos en línea;
  - no se puede incrustar en otra página;
  - aislamiento entre orígenes (`Cross-Origin-Opener-Policy` y `Cross-Origin-Resource-Policy`);
  - sin acceso a cámara, micrófono, ubicación ni pagos (`Permissions-Policy`);
  - `nosniff`, `Referrer-Policy`;
  - nada en caché si tiene datos de la sesión.
- Los archivos adjuntos se comprueban por su contenido (no por lo que dice el navegador), se guardan con un nombre interno aleatorio y se descargan siempre como archivo, con una política de contenido propia que no deja ejecutar nada.
- **Nada de lo que llega del navegador llega crudo a una consulta:** un número que no cabe en la base (`/users/99999999999999999999`) es un 404, una página o una fecha fuera de rango se ignoran como cualquier filtro inválido, y una petición con el carácter nulo (que PostgreSQL no admite en un texto) se rechaza antes de leerla. Una prueba recorre todas las rutas con un número.

**Al arrancar**

- En producción, TicketNode **no arranca** con una `SECRET_KEY` de menos de 32 caracteres (firma la cookie de sesión) ni con el modo depuración (el depurador permite ejecutar código desde el navegador). En cualquier entorno rechaza el texto de ejemplo de esta guía (y del README) como clave.

**Trazabilidad**

- Toda acción administrativa queda en una **auditoría de solo añadir**: quién, cuándo, qué cambió (antes y después) y por qué, sin contraseñas ni secretos. También el Administrador inicial y los recálculos de SLA, como acciones del sistema.
- El historial de cada ticket también es de solo añadir. Ninguna clave foránea borra en cascada, así que nada desaparece en silencio (hay una prueba para cada regla).

**Redes de seguridad automáticas.** `tests/test_route_protection.py` recorre **todas** las rutas registradas y falla si alguna se puede abrir sin iniciar sesión (salvo `/login`, `/health` y los archivos estáticos) o si alguna ruta POST acepta una petición sin token CSRF. `tests/test_route_authorization.py` comprueba el rol y la propiedad del ticket en cada ruta. Una ruta nueva queda cubierta sin tocar los tests.

---

## Manejo de errores

Cualquier error recibe una página de TicketNode con un mensaje comprensible, nunca la página técnica del framework: 400, 403, 404, 405 (una acción que la dirección no admite), 413 (archivo demasiado grande) y 500 tienen su texto, y cualquier otro uno genérico.

Ninguna página de error muestra la excepción, la pila, consultas SQL, rutas internas ni credenciales: eso queda solo en el log.

---

## Logging

El logging técnico utiliza el módulo estándar `logging` de Python. Los archivos se guardan en `instance/logs/` (o en `LOG_DIR`), **uno por proceso**:

| Archivo | Quién escribe |
| --- | --- |
| `ticketnode.log` | La aplicación web y los comandos |
| `scheduler.log` | El planificador (`run-scheduler`) |

Están separados porque el servidor web y el planificador funcionan a la vez: si escribieran el mismo archivo, en Windows la rotación fallaría (no se puede renombrar un archivo que otro programa tiene abierto) y el log crecería sin control.

La configuración predeterminada utiliza rotación por tamaño:

```text
5 MB por archivo
5 backups
```

Estos valores pueden modificarse mediante:

```env
LOG_LEVEL
LOG_MAX_BYTES
LOG_BACKUP_COUNT
```

No deben registrarse contraseñas, claves secretas, cookies, tokens ni URLs de base de datos con credenciales.
