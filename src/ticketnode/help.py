"""La ayuda de cada pantalla (docs/11, sección 41.1 quindecies).

Un tema es una o varias pantallas y unos pocos consejos. Aquí se decide qué ve cada persona: los
que son de otro rol, o de un módulo apagado, no llegan al navegador, igual que la navegación. Los
textos no nombran los estados de un ticket ni los plazos, porque el Administrador los cambia.

Para añadir ayuda a una pantalla basta con un `Topic`: el botón «?» y `/help` lo muestran solos.

Estos son los textos de fábrica. El Administrador puede cambiar, ocultar o agregar consejos: lo
suyo se guarda como artículos de tipo `AYUDA` (`knowledge/help_service.py`) y aquí se junta con lo
de fábrica. Lo que no tocó sigue saliendo de este archivo, también cuando cambia de versión.
"""

import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, replace

from . import settings
from .configuration import value_of
from .extensions import db
from .models import Article, ArticleType, HelpAudience
from .security import STAFF_ROLES, RoleCode, has_any_role

SUPERVISION = (RoleCode.SUPERVISOR, RoleCode.ADMINISTRADOR)
ADMIN = (RoleCode.ADMINISTRADOR,)
REQUESTER = (RoleCode.SOLICITANTE,)

AUDIENCES = {
    HelpAudience.TODOS: ("Todas las personas", None),
    HelpAudience.SOLICITANTE: ("Solicitantes", REQUESTER),
    HelpAudience.PERSONAL: ("Todo el personal", STAFF_ROLES),
    HelpAudience.TECNICO: ("Técnicos", (RoleCode.TECNICO,)),
    HelpAudience.SUPERVISION: ("Supervisores y Administradores", SUPERVISION),
    HelpAudience.ADMINISTRADOR: ("Administradores", ADMIN),
}
ADDED_ICON = "lightbulb"


def _slug(title: str) -> str:
    plain = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode().lower()

    return re.sub(r"[^a-z0-9]+", "-", plain).strip("-")


@dataclass(frozen=True)
class Tip:
    """Un consejo. `roles` es quién lo ve (None, todos) y `switch`, el módulo del que depende."""

    icon: str
    title: str
    text: str
    roles: tuple[RoleCode, ...] | None = None
    switch: settings.BoolSetting | None = None
    # Con qué se reconoce el texto propio del Administrador. Sale del título: si un día cambia el
    # título de un consejo, aquí va su clave anterior para no perder lo que se escribió sobre él.
    key: str = ""

    def __post_init__(self):
        if not self.key:
            object.__setattr__(self, "key", _slug(self.title))


@dataclass(frozen=True)
class Topic:
    """La ayuda de las pantallas cuyo endpoint empieza por alguno de `screens`."""

    key: str
    title: str
    icon: str
    intro: str
    screens: tuple[str, ...]
    tips: tuple[Tip, ...]
    roles: tuple[RoleCode, ...] | None = None
    switch: settings.BoolSetting | None = None
    # Añade el camino de un ticket, con los nombres y descripciones del catálogo.
    states: bool = False


_PROJECTS = {"roles": STAFF_ROLES, "switch": settings.PROJECTS_ENABLED}

TOPICS = (
    Topic(
        "inicio",
        "Tu inicio",
        "speedometer2",
        "Lo que necesita tu atención, de un vistazo.",
        ("main.dashboard",),
        (
            Tip("hand-index", "Cada número es un enlace", "Haz clic y verás exactamente los tickets que cuenta."),
            Tip(
                "patch-check",
                "Soluciones por revisar",
                "Si te avisamos de una, ábrela y dinos si resolvió tu problema. Si no, cuéntanos qué falta.",
                REQUESTER,
            ),
            Tip(
                "list-ol",
                "Qué atender primero",
                "Los tickets prioritarios ya vienen ordenados: empieza por el primero.",
                STAFF_ROLES,
            ),
            Tip(
                "graph-up",
                "Los últimos 30 días",
                "Si la línea de creados va por encima de la de resueltos, el trabajo se acumula.",
                STAFF_ROLES,
            ),
            Tip("search", "Busca desde cualquier pantalla", "Arriba busca tickets, artículos, tareas y equipos."),
        ),
    ),
    Topic(
        "tickets",
        "Buscar tickets",
        "card-list",
        "Encuentra un ticket y guarda la búsqueda que más usas.",
        ("tickets.list_tickets_page", "main.search_page"),
        (
            Tip("search", "Por número o por palabra", "Escribe #12 o palabras del problema; también se miran las soluciones."),
            Tip(
                "person",
                "También por persona",
                "El nombre de quien lo pidió también sirve para buscar.",
                STAFF_ROLES,
            ),
            Tip("funnel", "Más filtros", "Ahí están la categoría, la ubicación y las fechas. Se combinan entre sí."),
            Tip("bookmark", "Guarda la dirección", "Los filtros quedan en ella: guárdala en tus marcadores."),
            Tip(
                "bookmark-plus",
                "Vistas guardadas",
                "En «Vistas» guardas estos filtros con un nombre; quedan también en el menú.",
                STAFF_ROLES,
            ),
            Tip("filetype-xlsx", "Descárgalo", "CSV y Excel entregan lo mismo que ves, con tus filtros."),
        ),
        states=True,
    ),
    Topic(
        "crear-ticket",
        "Crear un ticket",
        "plus-circle",
        "Con un buen título y un ejemplo, la respuesta llega antes.",
        ("tickets.new_ticket",),
        (
            Tip(
                "chat-square-text",
                "Di qué pasa y dónde",
                "«La impresora del piso 2 no imprime en color» ayuda más que «no funciona».",
            ),
            Tip("signpost-split", "¿Incidente o requerimiento?", "Algo dejó de funcionar, o necesitas algo nuevo."),
            Tip("grid-3x3", "Una prioridad sugerida", "Indica a cuántos afecta y la urgencia. Tú decides si la usas."),
            Tip("list-check", "Cuenta qué hacías", "Qué esperabas, qué ocurrió y el mensaje exacto, si apareció uno."),
            Tip("ui-checks", "Solicitudes habituales", "Si lo que pides está arriba, elígela: pregunta justo lo necesario."),
            Tip("card-text", "Una guía según la categoría", "Algunas traen preguntas en la descripción: respóndelas."),
            Tip("paperclip", "Agrega una captura", "Arrastra los archivos a la zona punteada. En el celular puedes tomar una foto."),
            Tip("question-circle", "¿No sabes la categoría?", "Elige la última de la lista: el equipo la corrige."),
            Tip("shield-lock", "Nunca una contraseña", "Nadie la necesita para ayudarte."),
        ),
    ),
    Topic(
        "ticket",
        "Seguir un ticket",
        "ticket-detailed",
        "La conversación, los archivos y todo lo que pasó, en un solo lugar.",
        ("tickets.",),
        (
            Tip("chat-dots", "Responde aquí mismo", "Los comentarios avisan a quienes participan en el ticket.", REQUESTER),
            Tip(
                "patch-check",
                "Tú confirmas la solución",
                "Si resolvió tu problema, confírmala y se cierra. Si no, recházala y explica qué falta.",
                REQUESTER,
            ),
            Tip(
                "lock",
                "Comentario o nota interna",
                "El comentario lo lee quien pidió ayuda. La nota interna, solo el equipo.",
                STAFF_ROLES,
            ),
            Tip(
                "person-plus",
                "Tómalo",
                "Asígnatelo para que los demás sepan que ya lo estás viendo.",
                STAFF_ROLES,
            ),
            Tip(
                "hourglass-split",
                "¿Depende de otra persona?",
                "Ponlo en espera y elige el motivo: así se entiende por qué no avanza.",
                STAFF_ROLES,
            ),
            Tip(
                "broadcast",
                "Si le pasa a muchos",
                "En «Más acciones», declara el incidente masivo: todos ven el aviso.",
                STAFF_ROLES,
            ),
            Tip(
                "book",
                "Lo que aprendiste, sirve otra vez",
                "Al resolverlo puedes crear un artículo con la solución.",
                STAFF_ROLES,
            ),
            Tip("clock-history", "El historial", "Dice qué cambió, quién lo hizo y cuándo."),
        ),
        states=True,
    ),
    Topic(
        "proyectos",
        "Proyectos",
        "kanban",
        "El trabajo con un objetivo, un plazo y varias personas.",
        ("projects.",),
        (
            Tip("layout-text-window", "Empieza con una plantilla", "Trae las tareas y calcula sus fechas desde el día en que empiezas."),
            Tip("star", "Tus favoritos primero", "La estrella los pone arriba en tu lista. Nadie más la ve."),
            Tip("eye", "Quién lo ve", "Uno privado, sus participantes. Uno de equipo, también Supervisión de su grupo."),
            Tip("heart-pulse", "Cuenta cómo va", "Desde el Resumen, en una o dos frases. TicketNode lo compara con las fechas."),
            Tip("grid-1x2", "El panel", "Todos tus proyectos abiertos, con lo que necesita atención primero.", SUPERVISION),
        ),
        **_PROJECTS,
    ),
    Topic(
        "vistas",
        "Lista, Tablero y Tabla",
        "columns-gap",
        "Las mismas tareas, vistas como te convenga.",
        ("projects.list_page", "projects.board_page", "projects.table_page"),
        (
            Tip("pencil", "Cambia un dato con un clic", "El estado, las fechas o los responsables, sin abrir la tarea."),
            Tip("arrow-counterclockwise", "Deshacer", "El aviso de cada cambio lo ofrece durante unos segundos."),
            Tip("check2-square", "Varias a la vez", "En la Lista y la Tabla, marca sus casillas y elige qué cambiar abajo."),
            Tip("bookmark-star", "Guarda tu vista", "«Vistas» recuerda los filtros, los grupos y las columnas."),
        ),
        **_PROJECTS,
    ),
    Topic(
        "gantt",
        "El Gantt",
        "bar-chart-steps",
        "Cada barra es una tarea, y cada flecha dice qué espera a qué.",
        ("projects.gantt_page", "projects.baseline_new", "projects.reschedule_page"),
        (
            Tip("hand-index", "Señala una tarea", "En azul, lo que va antes. En morado, lo que viene después."),
            Tip("arrows-move", "Arrastra para mover", "Desde una orilla la alargas. Antes de mover otras tareas, verás cuáles cambian."),
            Tip("bezier2", "Une dos tareas", "Lleva uno de los círculos de la barra hasta la otra. Puede hacerlo quien gestiona el proyecto."),
            Tip("lightning-charge", "Ruta crítica", "Pinta las tareas que no pueden atrasarse sin atrasar el proyecto."),
            Tip("layers", "Línea base", "Una foto del plan, para saber después cuánto se movió."),
        ),
        **_PROJECTS,
    ),
    Topic(
        "backlog",
        "Backlog, sprints y métricas",
        "stack",
        "Lo que espera, lo que se hace ahora y a qué ritmo sale.",
        ("projects.backlog_page", "projects.sprint_", "projects.metrics_page", "projects.flow_page"),
        (
            Tip("sort-down", "Lo importante, arriba", "Arrastra cada tarea a su lugar o usa sus flechas."),
            Tip("speedometer", "No comprometas de más", "La velocidad dice cuántos puntos termina el equipo por sprint."),
            Tip("graph-down", "Lee el avance", "Si «Lo que falta» va sobre la línea cortada, el sprint va atrasado."),
            Tip("arrow-right-circle", "Al cerrar un sprint", "Eliges si lo pendiente pasa al siguiente o vuelve al backlog."),
        ),
        **_PROJECTS,
    ),
    Topic(
        "automatizacion",
        "Automatización",
        "robot",
        "Lo que el proyecto hace solo, para que no tengas que recordarlo.",
        ("projects.automation_page", "projects.rule_", "projects.recurring_"),
        (
            Tip("arrow-repeat", "Tareas que se repiten", "Las programas una vez y se crean el día que toca."),
            Tip("play-circle", "Prueba antes de encender", "Una regla nace apagada y te muestra qué haría hoy."),
            Tip("clock-history", "Siempre queda escrito", "Lo que hace una regla aparece en el historial como «Sistema»."),
        ),
        **_PROJECTS,
    ),
    Topic(
        "tarea",
        "Una tarea",
        "check2-square",
        "Qué hay que hacer, quién lo hace y para cuándo.",
        ("tasks.",),
        (
            Tip("at", "Nombra a alguien", "Escribe @ y su usuario en un comentario para avisarle."),
            Tip("diagram-2", "Divídela", "El avance y las fechas se calculan con sus subtareas."),
            Tip("sign-stop", "¿No puedes avanzar?", "Bloquéala y escribe qué lo impide. Su estado no cambia."),
            Tip("bell", "Síguela", "Te avisa de sus comentarios y sus cambios de estado."),
        ),
        **_PROJECTS,
    ),
    Topic(
        "mis-tareas",
        "Mis tareas y calendario",
        "calendar3",
        "Todo lo que tienes por hacer, y cuándo.",
        ("my_tasks.", "calendar."),
        (
            Tip("check-circle", "Termina una con un clic", "En «Mis tareas», marca su casilla."),
            Tip("calendar-check", "Empieza por lo vencido", "Después viene lo de hoy y lo de los próximos 7 días."),
            Tip("toggles", "Elige qué ver", "El calendario recuerda en tu cuenta las tareas y proyectos que marcaste."),
        ),
        **_PROJECTS,
    ),
    Topic(
        "carga",
        "Carga de trabajo",
        "people",
        "Cómo está repartido el trabajo. No es un ranking.",
        ("workload.", "reassignment."),
        (
            Tip("hand-index", "Cada número es un enlace", "Abre el listado con esos tickets."),
            Tip("calendar-week", "Por semana", "Compara las horas de trabajo con las disponibles. Es una estimación."),
            Tip("rulers", "Para que sirva, estima", "Una tarea sin horas o sin fechas no suma.", switch=settings.PROJECTS_ENABLED),
            Tip(
                "arrow-left-right",
                "Reasigna sin miedo",
                "Antes de confirmar ves quién recibe cada ticket. Hasta entonces no cambia nada.",
                SUPERVISION,
            ),
        ),
        STAFF_ROLES,
    ),
    Topic(
        "ausencias",
        "Ausencias",
        "person-dash",
        "Quién no está y hasta cuándo.",
        ("absences.",),
        (
            Tip("calendar-plus", "Registra la tuya", "No necesita aprobación. Si es un solo día, deja vacío el último."),
            Tip("eye-slash", "El motivo es reservado", "Lo ven tú, tu Supervisor y el Administrador. Los demás, solo los días."),
            Tip("ticket", "Tus tickets siguen contigo", "Supervisión ve cuántos tienes y puede repartirlos."),
        ),
        STAFF_ROLES,
    ),
    Topic(
        "conocimiento",
        "Base de conocimiento",
        "book",
        "Guías para resolver algo sin esperar.",
        ("knowledge.",),
        (
            Tip("search", "Busca con tus palabras", "«Impresoras» también encuentra «impresora», y las tildes no importan."),
            Tip("plus-circle", "¿No está?", "Crea un ticket. Mientras escribes el título te sugerimos guías."),
            Tip("pencil-square", "Escribe un borrador", "Supervisión lo revisa y lo publica.", (RoleCode.TECNICO,)),
            Tip("send-check", "Publica y destaca", "Un artículo público lo leen también los Solicitantes.", SUPERVISION),
        ),
    ),
    Topic(
        "activos",
        "Activos",
        "pc-display",
        "Qué equipos hay, en qué condición y quién los tiene.",
        ("assets.",),
        (
            Tip("person-check", "Entrega un equipo", "«Asignar», en su ficha. El historial guarda a todos los que lo tuvieron."),
            Tip("link-45deg", "Únelo a su ticket", "Así se sabe cuántas veces ha fallado."),
            Tip("arrow-clockwise", "Revisar reemplazo", "Marca los que cumplieron su vida útil o fallan seguido."),
            Tip("filetype-csv", "Importa muchos", "Con la plantilla CSV. Primero se revisa el archivo y después se guarda."),
            Tip("download", "Llévate el inventario", "CSV y Excel descargan los equipos que estás viendo, con los filtros que elegiste."),
        ),
        STAFF_ROLES,
    ),
    Topic(
        "reportes",
        "Reportes",
        "bar-chart",
        "Si el servicio mejora, qué conviene mirar y de dónde viene el trabajo.",
        ("reports.",),
        (
            Tip("calendar-range", "Elige el período", "Cada cifra se compara con el anterior de la misma duración."),
            Tip("lightbulb", "Empieza por las frases", "«Lo que conviene mirar» resume lo más importante del período."),
            Tip("graph-up", "Lee los gráficos", "Pasa el puntero por un punto, o usa las flechas del teclado. Todos tienen su tabla."),
            Tip("distribute-vertical", "Media y mediana", "La mediana no se deja arrastrar por un caso excepcional."),
            Tip("hand-index", "Llega al detalle", "Los números enlazados abren el listado que los explica."),
            Tip("file-earmark-excel", "Compártelo", "El Excel trae portada y gráficos. Con «Imprimir» puedes guardarlo como PDF."),
        ),
        STAFF_ROLES,
    ),
    Topic(
        "notificaciones",
        "Notificaciones",
        "bell",
        "Lo que pasó en lo tuyo mientras no mirabas.",
        ("notifications.",),
        (
            Tip("circle-fill", "El punto azul", "Marca lo que todavía no has leído."),
            Tip("box-arrow-in-right", "Ábrela", "Te lleva a lo que pasó y queda como leída."),
        ),
    ),
    Topic(
        "grupos",
        "Grupos",
        "diagram-3",
        "Los equipos que atienden los tickets.",
        ("groups.",),
        (
            Tip("person-plus", "Agrega técnicos", "Desde la página de cada grupo."),
            Tip("person-badge", "Sus supervisores", "Los designa el Administrador. Pueden ser varios.", ADMIN),
        ),
        SUPERVISION,
    ),
    Topic(
        "programados",
        "Tickets programados",
        "calendar-event",
        "Los tickets que TicketNode crea solo cada cierto tiempo.",
        ("recurring_tickets.",),
        (
            Tip("clock-history", "Los crea el planificador", "Tiene que estar en marcha; si la fecha no es laboral, crea el siguiente día."),
            Tip("pause-circle", "Pausar no borra", "Los tickets ya creados se conservan."),
        ),
        SUPERVISION,
    ),
    Topic(
        "respuestas",
        "Respuestas predefinidas",
        "chat-square-text",
        "Los textos que el equipo inserta al comentar un ticket.",
        ("replies.",),
        (
            Tip("braces", "Dos marcadores", "{solicitante} se cambia por su nombre y {ticket}, por el número."),
            Tip("pencil", "Se revisan antes de enviar", "Elegir una solo copia su texto: nada se publica solo."),
            Tip("slash-circle", "Desactiva lo que ya no sirve", "Deja de ofrecerse; los comentarios publicados no cambian."),
        ),
        SUPERVISION,
    ),
    Topic(
        "administracion",
        "Administración",
        "gear",
        "Las personas, los catálogos y las reglas de TicketNode.",
        ("admin.", "users.", "catalogs.", "sla.", "ticket_rules."),
        (
            Tip("person-slash", "Nada se borra", "Una cuenta o una categoría se desactiva, y su historia se conserva."),
            Tip("arrow-counterclockwise", "Vuelve al valor inicial", "Lo que cambiaste dice «Valor propio» y se puede restablecer."),
            Tip("stopwatch", "Los objetivos de atención", "Se definen por prioridad y se miden en horas de trabajo.", switch=settings.SLA_ENABLED),
            Tip("journal-check", "Auditoría", "Quién cambió qué, con el antes y el después."),
            Tip("activity", "Estado del sistema", "Dice si la base, el planificador y los respaldos están al día."),
        ),
        ADMIN,
    ),
    Topic(
        "cuenta",
        "Mi cuenta",
        "person",
        "Tus datos y cómo quieres ver TicketNode.",
        ("account.",),
        (
            Tip(
                "eyeglasses",
                "Que se lea cómodo",
                "Elige el tema, el tamaño del texto y el contraste aquí o en el menú de tu nombre.",
            ),
            Tip("key", "Tu contraseña", "Una frase larga es fácil de recordar y difícil de adivinar."),
            Tip("pc-display", "Mis equipos", "Los que tienes asignados. Si uno falla, menciónalo en tu ticket."),
            Tip("keyboard", "Atajos de teclado", "Se activan o se desactivan aquí.", STAFF_ROLES, settings.PROJECTS_ENABLED),
        ),
    ),
)


@dataclass(frozen=True)
class HelpItem:
    """Un consejo como está ahora. `article` es lo que guardó el Administrador, si lo hay, y
    `factory`, el texto original, si no lo agregó él."""

    tip: Tip
    factory: Tip | None = None
    article: Article | None = None

    @property
    def ref(self) -> str:
        """Cómo se nombra en una dirección: la clave de fábrica o el número de lo agregado."""
        return self.factory.key if self.factory else str(self.article.id)

    @property
    def hidden(self) -> bool:
        return self.article is not None and not self.article.activo

    @property
    def changed(self) -> bool:
        """Un consejo de fábrica con texto propio."""
        return self.factory is not None and self.article is not None and self.article.publicado

    @property
    def version(self) -> int:
        return self.article.version if self.article else 0


def topic_items(topic: Topic, articles: list[Article]) -> list[HelpItem]:
    """Todos los consejos de un tema, también los ocultos: los de fábrica y después los
    agregados."""
    own = {article.ayuda_clave: article for article in articles if article.ayuda_clave}
    items = []

    for tip in topic.tips:
        article = own.get(tip.key)
        # Sin publicar rige el texto de fábrica: el artículo solo conserva sus versiones.
        shown = (
            replace(tip, title=article.titulo, text=article.contenido)
            if article is not None and article.publicado
            else tip
        )
        items.append(HelpItem(shown, tip, article))

    return items + [
        HelpItem(
            Tip(
                ADDED_ICON,
                article.titulo,
                article.contenido,
                AUDIENCES[HelpAudience(article.ayuda_audiencia)][1],
            ),
            article=article,
        )
        for article in articles
        if not article.ayuda_clave
    ]


def help_articles(topic: str | None = None) -> dict[str, list[Article]]:
    """Lo que el Administrador cambió o agregó, por tema. Una sola consulta."""
    query = db.select(Article).where(Article.tipo == ArticleType.AYUDA.value).order_by(Article.id)

    if topic is not None:
        query = query.where(Article.ayuda_tema == topic)

    found = defaultdict(list)

    for article in db.session.scalars(query):
        found[article.ayuda_tema].append(article)

    return found


def topics_for(user) -> list[Topic]:
    """Los temas de `user`, cada uno solo con sus consejos."""
    own = help_articles()
    topics = []

    for topic in TOPICS:
        if not _applies(user, topic):
            continue

        tips = tuple(
            item.tip
            for item in topic_items(topic, own[topic.key])
            if not item.hidden and _applies(user, item.tip)
        )

        if tips or topic.states:
            topics.append(replace(topic, tips=tips))

    return topics


def topic_key(endpoint: str | None) -> str | None:
    """El tema de una pantalla: el del prefijo más largo, que es el más concreto."""
    found = [
        (len(screen), topic.key)
        for topic in TOPICS
        for screen in topic.screens
        if (endpoint or "").startswith(screen)
    ]

    return max(found)[1] if found else None


def _applies(user, item: Tip | Topic) -> bool:
    if item.roles is not None and not has_any_role(user, *item.roles):
        return False

    return item.switch is None or value_of(item.switch)
