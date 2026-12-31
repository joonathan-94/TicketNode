"""Los proyectos de demostración: uno por cada forma de trabajo y otro más de Scrum.

Son los mismos equipos, personas y tickets del resto de la demostración: la sucursal que renueva sus
computadores, la red que falla en la bodega, el sistema que la bodega pidió, una certificación
personal y un portal que ya lleva varios sprints. Las fechas son **días hábiles contados desde el
día de la carga**: -3 es hace tres y 5, dentro de cinco. Lo que ya ocurrió (crear, comentar, cambiar
de estado) lleva siempre uno negativo.
"""

from dataclasses import dataclass, field

MARCELA, MATIAS = "marcela.rojas", "matias.fuentes"
DIEGO, VALENTINA = "diego.soto", "valentina.pizarro"
FELIPE, FRANCISCA = "felipe.araya", "francisca.munoz"

TODO, DOING, DONE = "Por hacer", "En curso", "Hecha"


@dataclass(frozen=True)
class DemoTask:
    title: str
    # El plan: inicio y término. Un hito solo tiene término, y las de una tarea con subtareas
    # salen de ellas.
    start: int | None = None
    end: int | None = None
    who: tuple[str, ...] = ()
    kind: str = "TAREA"
    priority: str | None = None
    # O puntos, en un proyecto Scrum.
    hours: str | None = None
    description: str | None = None
    labels: tuple[str, ...] = ()
    # Por el nombre del campo. Una fecha es un día hábil; una lista, el nombre de su opción.
    values: dict[str, str | int] = field(default_factory=dict)
    steps: tuple[tuple[str, bool], ...] = ()
    tickets: tuple[str, ...] = ()
    assets: tuple[str, ...] = ()
    # A qué tareas del mismo proyecto espera: su título, el tipo y los días de espera.
    waits: tuple[tuple[str, str, int], ...] = ()
    # La historia: cuándo se creó (si no lo dice, con su tarea madre o al día siguiente del
    # proyecto), a qué estados pasó, qué se dijo, cuánto lleva y si está detenida.
    created: int | None = None
    # En qué estado nace; si no lo dice, en el primero de «Por hacer».
    state: str | None = None
    moves: tuple[tuple[int, str], ...] = ()
    # Si la programación no la mueve.
    fixed: bool = False
    comments: tuple[tuple[int, str, str], ...] = ()
    progress: tuple[int, int] | None = None
    blocked: tuple[int, str] | None = None
    children: tuple["DemoTask", ...] = ()


@dataclass(frozen=True)
class DemoView:
    """Una vista compartida. En `params`, «campo:Sede» y «etiqueta:Compras» son los de su proyecto."""

    name: str
    kind: str
    params: dict[str, tuple[str, ...]]


@dataclass(frozen=True)
class DemoBaseline:
    """La línea base con la que se compara: el plan de `day`, donde `planned` es lo que cambió desde
    entonces. Las demás tareas están igual."""

    note: str
    day: int
    planned: dict[str, tuple[int | None, int]]


@dataclass(frozen=True)
class DemoSprint:
    """Un sprint. El que empieza después de hoy queda planificado; de los otros, el último queda
    activo y los anteriores, cerrados: lo que no se terminó pasa al siguiente."""

    goal: str
    created: int
    start: int
    end: int
    capacity: str
    # Los títulos de las que se eligieron al crearlo y, con su día, de las que entraron después.
    tasks: tuple[str, ...]
    late: tuple[tuple[int, str], ...] = ()


@dataclass(frozen=True)
class DemoRelease:
    """Una versión. Sin `published` sigue planificada; con él, salió ese día."""

    name: str
    about: str
    created: int
    planned: int
    tasks: tuple[str, ...]
    published: int | None = None


@dataclass(frozen=True)
class DemoReport:
    """Un error que un ticket de la demostración le escaló al proyecto. Con `rejected` ya se
    revisó."""

    ticket: str
    title: str
    who: str
    description: str
    rejected: str | None = None


@dataclass(frozen=True)
class DemoUpdate:
    """Cómo iba el proyecto, contado por su Responsable. `by_dates` y `percent` son la salud que
    daban sus fechas y el avance de ese día: hoy ya son otros."""

    day: int
    health: str
    by_dates: str
    percent: int
    text: str


@dataclass(frozen=True)
class DemoProject:
    name: str
    goal: str
    method: str
    kind: str
    lead: str
    members: tuple[str, ...]
    # Cuándo se creó y, en días también, el plan.
    created: int
    start: int
    end: int
    priority: str | None = None
    # Con grupo es de equipo; sin él, privado.
    group: str | None = None
    leads: tuple[str, ...] = ()
    labels: tuple[tuple[str, str], ...] = ()
    fields: tuple[tuple[str, str, str], ...] = ()
    views: tuple[DemoView, ...] = ()
    tasks: tuple[DemoTask, ...] = ()
    favorite_of: tuple[str, ...] = ()
    baseline: DemoBaseline | None = None
    sprints: tuple[DemoSprint, ...] = ()
    releases: tuple[DemoRelease, ...] = ()
    # Con alguno, el proyecto recibe errores desde los tickets.
    reports: tuple[DemoReport, ...] = ()
    updates: tuple[DemoUpdate, ...] = ()


@dataclass(frozen=True)
class DemoTicketTask:
    """Una tarea interna de un ticket de la demostración."""

    ticket: str
    title: str
    who: str
    due: int
    done: bool = False


RENEWAL = DemoProject(
    name="Renovación de equipos de la sucursal",
    goal=(
        "Reemplazar los computadores que ya cumplieron su vida útil en las dos sucursales, sin que "
        "nadie pierda un día de trabajo ni sus archivos."
    ),
    method="CLASICO",
    kind="TI",
    lead=MATIAS,
    leads=(MARCELA,),
    members=(DIEGO, FELIPE, FRANCISCA),
    group="Soporte Usuarios",
    priority="ALTA",
    created=-24,
    start=-20,
    end=20,
    labels=(("Compras", "purple"), ("Instalación", "blue"), ("Espera proveedor", "amber")),
    fields=(
        ("Proveedor", "TEXTO", ""),
        ("Costo", "NUMERO", ""),
        ("Entrega", "FECHA", ""),
        ("Sede", "LISTA", "Lo Marcoleta\nManuel Antonio Matta"),
        ("Aprobada", "CASILLA", ""),
    ),
    views=(
        DemoView(
            "Compras y entregas",
            "tabla",
            {
                "etiqueta": ("etiqueta:Compras",),
                "agrupar": ("campo:Sede",),
                "col": ("estado", "responsable", "termino", "campo:Proveedor", "campo:Costo",
                        "campo:Entrega", "campo:Aprobada"),
            },
        ),
        DemoView("Atrasadas", "lista", {"fecha": ("vencidas",)}),
    ),
    favorite_of=(MARCELA,),
    updates=(
        DemoUpdate(-13, "EN_PLAZO", "EN_PLAZO", 28,
                   "Ya sabemos qué equipos se cambian y el presupuesto quedó aprobado. Seguimos con las cotizaciones."),
        DemoUpdate(-8, "EN_PLAZO", "EN_PLAZO", 41,
                   "Cotizaciones listas y el pedido de los notebooks en camino. Sin novedades que preocupen."),
        DemoUpdate(-2, "EN_RIESGO", "EN_RIESGO", 48,
                   "El proveedor entrega los notebooks más tarde de lo que prometió y eso corre las "
                   "instalaciones.\n\nPropongo empezar por Contabilidad, que ya tiene su equipo, mientras llega el resto."),
    ),
    # El presupuesto se aprobó antes de lo previsto, pero las compras atrasaron todo lo demás.
    baseline=DemoBaseline(
        "Plan aprobado",
        -20,
        {
            "Planificación": (-20, -12),
            "Definir el modelo para cada área": (-16, -13),
            "Aprobar el presupuesto": (-13, -12),
            "Compra de equipos": (-11, 1),
            "Pedir las cotizaciones": (-11, -10),
            "Comprar los notebooks de Ventas y Bodega": (-9, -2),
            "Comprar la estación de Proyectos": (-7, -4),
            "Comprar bases y monitores": (-2, 1),
            "Instalación": (-4, 14),
            "Preparar la imagen con los programas de cada área": (-4, 2),
            "Renovar NB-0104 (bodega)": (3, 4),
            "Renovar NB-0101 (Contabilidad)": (4, 5),
            "Acompañar a cada persona el primer día": (3, 14),
            "Borrar los discos y dar de baja los equipos antiguos": (15, 18),
            "Entrega final a las sucursales": (None, 18),
        },
    ),
    tasks=(
        DemoTask(
            "Planificación", kind="ENTREGABLE",
            moves=((-20, DOING), (-13, DONE)),
            children=(
                DemoTask(
                    "Levantar los equipos que cumplieron su vida útil", start=-20, end=-17, hours="12",
                    who=(FELIPE,), moves=((-20, DOING), (-17, DONE)),
                    tickets=("inventario-notebooks-csv",),
                    comments=(
                        (-18, FELIPE, "Son cuatro notebooks y dos de escritorio. El inventario ya está al día."),
                    ),
                ),
                DemoTask(
                    "Definir el modelo para cada área", start=-16, end=-14, hours="6", who=(MATIAS,),
                    waits=(("Levantar los equipos que cumplieron su vida útil", "FI", 0),),
                    moves=((-16, DOING), (-14, DONE)),
                    description="Ventas y Bodega: 16 GB de memoria. Proyectos necesita tarjeta gráfica.",
                ),
                DemoTask(
                    "Aprobar el presupuesto", start=-14, end=-13, who=(MARCELA,), priority="ALTA",
                    waits=(("Definir el modelo para cada área", "FF", 1),),
                    moves=((-14, DOING), (-13, DONE)),
                ),
            ),
        ),
        DemoTask(
            "Compra de equipos", kind="ENTREGABLE", moves=((-12, DOING),),
            children=(
                DemoTask(
                    "Pedir las cotizaciones", start=-12, end=-9, hours="4", who=(FELIPE,),
                    labels=("Compras",), moves=((-12, DOING), (-9, DONE)),
                    waits=(("Aprobar el presupuesto", "FI", 0),),
                    values={"Proveedor": "Austral Computación", "Sede": "Lo Marcoleta"},
                    comments=(
                        (-9, FELIPE, "Llegaron las tres. La de Austral es la única con entrega en dos semanas."),
                    ),
                ),
                DemoTask(
                    "Comprar los notebooks de Ventas y Bodega", start=-8, end=0, hours="10", who=(MARCELA,),
                    priority="ALTA", labels=("Compras",), progress=(-2, 70), moves=((-8, DOING),),
                    waits=(("Pedir las cotizaciones", "FI", 0),),
                    values={
                        "Proveedor": "Austral Computación", "Costo": "4.798.000", "Entrega": 4,
                        "Sede": "Lo Marcoleta", "Aprobada": "si",
                    },
                    steps=(
                        ("Enviar la orden de compra", True),
                        ("Confirmar la fecha de entrega", True),
                        ("Recibir la factura", False),
                    ),
                    comments=(
                        (-3, MARCELA, "@felipe.araya el proveedor confirmó la entrega. ¿Queda lugar en la bodega?"),
                        (-2, FELIPE, "Sí, despejé el estante de la entrada."),
                    ),
                ),
                DemoTask(
                    "Comprar la estación de Proyectos", start=-6, end=-1, hours="5", who=(FRANCISCA,),
                    labels=("Compras", "Espera proveedor"), progress=(-4, 40), moves=((-6, DOING),),
                    waits=(("Pedir las cotizaciones", "FI", 2),),
                    blocked=(-4, "El proveedor no tiene stock de la tarjeta gráfica"),
                    values={
                        "Proveedor": "Gráfica Sur", "Costo": "2.390.000", "Entrega": 7,
                        "Sede": "Lo Marcoleta", "Aprobada": "si",
                    },
                    tickets=("licencia-autocad",),
                ),
                DemoTask(
                    "Comprar bases y monitores", start=0, end=3, hours="6", who=(FELIPE,), labels=("Compras",),
                    waits=(("Pedir las cotizaciones", "FI", 0),),
                    values={
                        "Proveedor": "Austral Computación", "Costo": "865.500", "Entrega": 8,
                        "Sede": "Manuel Antonio Matta",
                    },
                ),
            ),
        ),
        DemoTask(
            "Instalación", kind="ENTREGABLE",
            children=(
                DemoTask(
                    "Preparar la imagen con los programas de cada área", start=-3, end=4, hours="16",
                    who=(DIEGO,), labels=("Instalación",), progress=(-1, 50), moves=((-3, DOING),),
                    waits=(("Comprar los notebooks de Ventas y Bodega", "II", 5),),
                    steps=(
                        ("Windows y controladores", True),
                        ("Office, antivirus y VPN", True),
                        ("Programa de planos", False),
                        ("Prueba en un equipo limpio", False),
                    ),
                ),
                DemoTask(
                    "Renovar NB-0104 (bodega)", start=5, end=6, hours="10", who=(DIEGO,), labels=("Instalación",),
                    values={"Sede": "Lo Marcoleta"}, assets=("NB-0104", "NB-0112"),
                    waits=(
                        ("Preparar la imagen con los programas de cada área", "FI", 0),
                        ("Comprar los notebooks de Ventas y Bodega", "FI", 0),
                    ),
                    tickets=("respaldo-notebook",),
                    description="Respaldar primero los archivos: el equipo se apaga solo.",
                ),
                DemoTask(
                    "Renovar NB-0101 (Contabilidad)", start=6, end=7, hours="8", who=(DIEGO,),
                    labels=("Instalación",), values={"Sede": "Manuel Antonio Matta"},
                    assets=("NB-0101",), waits=(("Renovar NB-0104 (bodega)", "II", 1),),
                ),
                DemoTask(
                    # Se acordó con la bodega: no se mueve sola.
                    "Renovar PC-0201 (bodega)", start=8, end=9, hours="8", labels=("Instalación",), fixed=True,
                    values={"Sede": "Lo Marcoleta"}, assets=("PC-0201",),
                    waits=(
                        ("Renovar NB-0101 (Contabilidad)", "FI", 0),
                        ("Comprar bases y monitores", "FI", 0),
                    ),
                ),
                DemoTask(
                    "Acompañar a cada persona el primer día", start=5, end=16, hours="24", who=(FELIPE, DIEGO),
                    waits=(("Renovar NB-0104 (bodega)", "II", 0),),
                ),
            ),
        ),
        DemoTask("Borrar los discos y dar de baja los equipos antiguos", start=16, end=20, hours="12", who=(FRANCISCA,),
                 # Un día antes de lo que debería: el Gantt lo muestra como no cumplida.
                 assets=("NB-0106",), waits=(("Acompañar a cada persona el primer día", "FI", 0),)),
        DemoTask("Entrega final a las sucursales", kind="HITO", end=20, who=(MARCELA,),
                 waits=(("Renovar PC-0201 (bodega)", "FI", 0),
                        ("Borrar los discos y dar de baja los equipos antiguos", "FI", 0))),
    ),
)

# Lo que el equipo de redes ya terminó: de aquí salen sus métricas de flujo. Casi todo toma de uno a
# cinco días; lo que se alargó fue lo que dependía de otros.
NETWORK_HISTORY = (
    DemoTask("Reemplazar los cables sueltos del mesón de ventas", start=-30, end=-29, who=(DIEGO,), created=-31,
             labels=("Cableado",), moves=((-30, DOING), (-29, DONE))),
    DemoTask("Actualizar el firmware de los puntos de acceso", start=-28, end=-26, who=(DIEGO,), created=-31,
             labels=("Wifi", "Seguridad"), moves=((-28, DOING), (-26, DONE))),
    DemoTask("Cambiar las claves de fábrica del switch de ventas", start=-25, end=-25, who=(DIEGO,), created=-27,
             priority="ALTA", labels=("Seguridad",), moves=((-25, DOING), (-25, DONE))),
    DemoTask("Pedir al proveedor el detalle de los cortes de Internet", start=-26, end=-16, who=(MARCELA,), created=-28,
             moves=((-26, DOING), (-16, DONE)),
             comments=((-20, MARCELA, "Insistí por segunda vez. Prometen el informe para esta semana."),)),
    DemoTask("Mover el punto de acceso de la entrada", start=-23, end=-20, who=(VALENTINA,), created=-25,
             labels=("Wifi",), moves=((-23, DOING), (-20, DONE))),
    DemoTask("Etiquetar las bocas de red de las oficinas", start=-17, end=-13, who=(DIEGO,), created=-24,
             labels=("Cableado",), moves=((-17, DOING), (-13, DONE))),
    DemoTask("Quitar del wifi los equipos que ya no se usan", start=-16, end=-15, who=(VALENTINA,), created=-18,
             labels=("Wifi", "Seguridad"), moves=((-16, DOING), (-15, DONE))),
    DemoTask("Cambiar el cable del reloj control", start=-14, end=-14, who=(VALENTINA,), created=-15,
             priority="ALTA", labels=("Cableado",), moves=((-14, DOING), (-14, DONE))),
    DemoTask("Separar los canales del wifi de la sucursal", start=-13, end=-11, who=(VALENTINA,), created=-19,
             labels=("Wifi",), moves=((-13, DOING), (-11, DONE))),
    DemoTask("Guardar una copia de la configuración de cada equipo", start=-12, end=-7, who=(DIEGO,), created=-20,
             labels=("Seguridad",), moves=((-12, DOING), (-7, DONE))),
    DemoTask("Bloquear los puertos de red sin uso", start=-6, end=-5, who=(DIEGO,), created=-14,
             labels=("Seguridad", "Cableado"), moves=((-6, DOING), (-5, DONE))),
)

NETWORK = DemoProject(
    name="Mejoras de la red y el wifi",
    goal="Terminar con los cortes de la bodega y la sala de reuniones, un problema a la vez.",
    method="KANBAN",
    kind="INFRAESTRUCTURA",
    lead=MARCELA,
    members=(VALENTINA, DIEGO),
    group="Soporte Redes",
    priority="MEDIA",
    updates=(
        # Hace más de una semana: el planificador lo recuerda.
        DemoUpdate(-18, "EN_PLAZO", "EN_PLAZO", 46,
                   "La señal ya está medida y el gabinete de la bodega, ordenado. Ahora vienen los cambios que se notan."),
        DemoUpdate(-8, "EN_PLAZO", "EN_RIESGO", 58,
                   "Vamos bien. Falta que llegue el switch nuevo para cerrar lo de la bodega."),
    ),
    created=-32,
    start=-30,
    end=30,
    labels=(("Wifi", "blue"), ("Cableado", "slate"), ("Seguridad", "purple")),
    fields=(("Sede", "LISTA", "Lo Marcoleta\nManuel Antonio Matta"),),
    tasks=(
        *NETWORK_HISTORY,
        DemoTask("Medir la señal en las dos sucursales", start=-29, end=-25, who=(VALENTINA,), created=-30,
                 labels=("Wifi",), moves=((-29, DOING), (-25, DONE))),
        DemoTask("Ordenar y rotular el gabinete de la bodega", start=-22, end=-18, who=(DIEGO,), created=-26,
                 labels=("Cableado",), values={"Sede": "Lo Marcoleta"}, moves=((-22, DOING), (-18, DONE))),
        DemoTask("Cambiar la clave del wifi de visitas", start=-9, end=-8, who=(VALENTINA,), created=-12,
                 labels=("Wifi", "Seguridad"), tickets=("wifi-visitas-clave",),
                 moves=((-9, DOING), (-8, DONE))),
        DemoTask(
            "Instalar un segundo punto de acceso en la bodega", start=-6, end=1, hours="15", who=(VALENTINA,), created=-15,
            priority="ALTA", labels=("Wifi",), values={"Sede": "Lo Marcoleta"}, progress=(-2, 60),
            moves=((-6, DOING),), tickets=("wifi-bodega", "wifi-bodega-otra-vez"), assets=("RED-0702",),
            steps=(("Pasar el cable hasta el techo", True), ("Montar el equipo", True), ("Probar con la pistola lectora", False)),
            comments=((-2, VALENTINA, "El equipo ya está montado. Falta probarlo con la bodega funcionando."),),
        ),
        DemoTask(
            "Reemplazar el switch de la bodega", start=-4, end=-1, hours="12", who=(DIEGO,), created=-10,
            priority="CRITICA", labels=("Cableado",), values={"Sede": "Lo Marcoleta"}, progress=(-3, 30),
            moves=((-4, DOING),), tickets=("switch-bodega-puertos",), assets=("RED-0701",),
            blocked=(-2, "Hay que cortar la red un sábado y falta la autorización de la bodega"),
            comments=((-2, DIEGO, "@marcela.rojas ¿me ayudas a coordinar el corte con Ignacio?"),),
        ),
        DemoTask("Punto de red en la sala de reuniones", start=-1, end=2, hours="9", who=(VALENTINA,), created=-5,
                 labels=("Cableado",), tickets=("punto-red-sala-reuniones",), moves=((-1, DOING),),
                 values={"Sede": "Manuel Antonio Matta"}),
        DemoTask("Mejorar la señal de la sala de reuniones", start=3, end=6, hours="14", who=(VALENTINA,), created=-4,
                 priority="ALTA", labels=("Wifi",), tickets=("cobertura-wifi-reuniones",),
                 waits=(("Punto de red en la sala de reuniones", "FI", 0),),
                 values={"Sede": "Manuel Antonio Matta"}),
        DemoTask("Separar la red de visitas de la interna", start=6, end=10, hours="36", who=(DIEGO,), created=-8,
                 waits=(("Reemplazar el switch de la bodega", "FI", 0),),
                 labels=("Seguridad",)),
        DemoTask("Renovar la garantía del punto de acceso", end=8, created=-3, labels=("Wifi",),
                 assets=("RED-0702",)),
        DemoTask("Avisar cuando se cae un enlace", created=-7, state="Ideas", labels=("Seguridad",)),
        DemoTask("Plano de la red de cada sucursal", created=-6, state="Ideas", labels=("Cableado",)),
    ),
)

INVENTORY = DemoProject(
    name="Sistema de inventario de la bodega",
    goal="Que la bodega sepa qué tiene y dónde está, sin la planilla que hoy se corrige a mano.",
    method="SCRUM",
    kind="DESARROLLO",
    lead=FRANCISCA,
    members=(MARCELA, FELIPE),
    created=-28,
    start=-25,
    end=35,
    labels=(("Interfaz", "blue"), ("Datos", "purple"), ("Terreno", "green")),
    fields=(
        ("Módulo", "LISTA", "Productos\nMovimientos\nInformes"),
        ("Probada por", "PERSONA", ""),
    ),
    views=(DemoView("Por módulo", "tabla", {"agrupar": ("campo:Módulo",)}),),
    favorite_of=(FRANCISCA,),
    sprints=(
        DemoSprint(
            "Encontrar cualquier producto sin abrir la planilla.", created=-26, start=-25, end=-11,
            capacity="20",
            tasks=(
                "Como bodeguero, quiero buscar un producto por su código",
                "Cargar los productos desde la planilla actual",
                "Como bodeguero, quiero registrar una entrada con la pistola lectora",
            ),
        ),
        DemoSprint(
            "Registrar lo que entra y lo que sale con la pistola lectora.", created=-11, start=-10, end=4,
            capacity="20",
            tasks=("Como bodeguero, quiero registrar una salida con su destino",),
            late=(
                (-9, "Los códigos con cero inicial se guardan sin el cero"),
                (-1, "La salida acepta más unidades de las que hay"),
            ),
        ),
        DemoSprint(
            "Usarlo en la bodega y dejar la planilla.", created=-1, start=5, end=19, capacity="20",
            tasks=(
                "Usar la tableta para inventariar en terreno",
                "Primera versión en uso en la bodega",
            ),
        ),
    ),
    releases=(
        DemoRelease(
            "0.1", "Buscar cualquier producto desde el computador.", created=-26, planned=-12,
            published=-13,
            tasks=(
                "Como bodeguero, quiero buscar un producto por su código",
                "Cargar los productos desde la planilla actual",
            ),
        ),
        DemoRelease(
            "0.2", "Registrar lo que entra y lo que sale.", created=-13, planned=5,
            tasks=(
                "Los códigos con cero inicial se guardan sin el cero",
                "Como bodeguero, quiero registrar una entrada con la pistola lectora",
                "Como bodeguero, quiero registrar una salida con su destino",
                "La salida acepta más unidades de las que hay",
            ),
        ),
        DemoRelease(
            "1.0", "La bodega deja la planilla.", created=-2, planned=15,
            tasks=("Usar la tableta para inventariar en terreno",),
        ),
    ),
    reports=(
        DemoReport(
            "factura-electronica-error", "No se puede emitir una factura", VALENTINA,
            "Al emitir una factura aparece un error rojo. Hay seis pendientes de enviar.",
            rejected="Las facturas se emiten en el sistema contable, no en el de la bodega: hay que "
            "pedirlo a su proveedor.",
        ),
        DemoReport(
            "usuario-nuevo-sistema", "No hay cómo dar acceso a una persona nueva", DIEGO,
            "Cada vez que entra alguien a la bodega hay que pedirle el acceso a quien programa el "
            "sistema. Tendría que poder darlo la jefatura.",
        ),
    ),
    tasks=(
        DemoTask(
            "Productos", kind="EPICA", created=-26, values={"Módulo": "Productos"},
            moves=((-25, DOING), (-6, DONE)),
            children=(
                DemoTask("Como bodeguero, quiero buscar un producto por su código", kind="HISTORIA",
                         start=-25, end=-20, hours="5", who=(FRANCISCA,), labels=("Interfaz",),
                         values={"Módulo": "Productos", "Probada por": FELIPE},
                         moves=((-25, DOING), (-21, "En pruebas"), (-20, DONE))),
                DemoTask("Cargar los productos desde la planilla actual", start=-19, end=-14, hours="8",
                         who=(FRANCISCA,), labels=("Datos",),
                         values={"Módulo": "Productos", "Probada por": FELIPE},
                         moves=((-19, DOING), (-15, "En pruebas"), (-14, DONE)),
                         comments=((-14, FELIPE, "Revisé 50 productos al azar y coinciden con el estante."),)),
                DemoTask("Los códigos con cero inicial se guardan sin el cero", kind="ERROR", start=-9, end=-6,
                         hours="2", who=(FRANCISCA,), priority="ALTA", created=-10, labels=("Datos",),
                         values={"Módulo": "Productos", "Probada por": FELIPE},
                         moves=((-9, DOING), (-7, "En pruebas"), (-6, DONE))),
            ),
        ),
        DemoTask(
            "Movimientos", kind="EPICA", created=-26, values={"Módulo": "Movimientos"},
            moves=((-12, DOING),),
            children=(
                DemoTask("Como bodeguero, quiero registrar una entrada con la pistola lectora",
                         kind="HISTORIA", start=-12, end=-2, hours="8", who=(FRANCISCA,), progress=(-3, 90),
                         labels=("Interfaz", "Terreno"), assets=("PER-0601",), tickets=("pistola-lectora",),
                         values={"Módulo": "Movimientos", "Probada por": FELIPE},
                         moves=((-12, DOING), (-3, "En pruebas"))),
                DemoTask("Como bodeguero, quiero registrar una salida con su destino", kind="HISTORIA",
                         start=-5, end=4, hours="5", who=(FRANCISCA,), progress=(-1, 35), labels=("Interfaz",),
                         values={"Módulo": "Movimientos"}, moves=((-5, DOING),),
                         waits=(("Como bodeguero, quiero registrar una entrada con la pistola lectora", "II", 3),)),
                DemoTask("La salida acepta más unidades de las que hay", kind="ERROR", start=1, end=3, hours="3",
                         who=(FRANCISCA,), priority="ALTA", created=-2, labels=("Datos",),
                         values={"Módulo": "Movimientos"},
                         description="Con 3 unidades en el estante se puede registrar una salida de 5."),
                DemoTask("Usar la tableta para inventariar en terreno", kind="MEJORA", start=6, end=12,
                         hours="8", who=(FELIPE,), labels=("Terreno",), assets=("TAB-0511",),
                         values={"Módulo": "Movimientos"},
                         waits=(("Como bodeguero, quiero registrar una salida con su destino", "FI", 0),
                                ("La salida acepta más unidades de las que hay", "FI", 0))),
            ),
        ),
        DemoTask(
            "Informes", kind="EPICA", created=-20, state="Por planificar", values={"Módulo": "Informes"},
            children=(
                DemoTask("Como jefe de bodega, quiero saber qué productos se están acabando", kind="HISTORIA",
                         state="Por planificar", hours="5", labels=("Datos",), values={"Módulo": "Informes"}),
                DemoTask("Exportar el inventario a Excel", kind="MEJORA", state="Por planificar", hours="3",
                         values={"Módulo": "Informes"}),
            ),
        ),
        DemoTask("Primera versión en uso en la bodega", kind="HITO", end=15, who=(FRANCISCA,), created=-20,
                 waits=(("Usar la tableta para inventariar en terreno", "FI", 0),)),
    ),
)

CERTIFICATION = DemoProject(
    name="Certificación de redes",
    goal="Rendir el examen con todos los temas estudiados y dos ensayos aprobados.",
    method="PERSONAL",
    kind="PERSONAL",
    lead=VALENTINA,
    members=(),
    created=-19,
    start=-18,
    end=25,
    labels=(("Teoría", "slate"), ("Práctica", "green")),
    favorite_of=(VALENTINA,),
    tasks=(
        DemoTask("Inscribirse y pagar el examen", start=-18, end=-17, who=(VALENTINA,),
                 moves=((-18, DOING), (-17, DONE))),
        DemoTask("Estudiar direccionamiento y subredes", start=-16, end=-8, hours="12", who=(VALENTINA,),
                 labels=("Teoría",), moves=((-16, DOING), (-8, DONE)),
                 waits=(("Inscribirse y pagar el examen", "FI", 0),)),
        DemoTask("Estudiar redes inalámbricas", start=-7, end=0, hours="10", who=(VALENTINA,),
                 labels=("Teoría",), progress=(-1, 75), moves=((-7, DOING),),
                 waits=(("Estudiar direccionamiento y subredes", "FI", 0),),
                 steps=(("Canales y bandas", True), ("Seguridad", True), ("Diseño de cobertura", True), ("Ejercicios", False))),
        DemoTask("Practicar VLAN con el switch de pruebas", start=1, end=8, hours="8", who=(VALENTINA,),
                 labels=("Práctica",), waits=(("Estudiar redes inalámbricas", "FI", 0),)),
        DemoTask("Primer ensayo del examen", start=10, end=10, hours="3", who=(VALENTINA,), labels=("Práctica",),
                 waits=(("Practicar VLAN con el switch de pruebas", "FI", 0),)),
        DemoTask("Repasar lo que falló y repetir el ensayo", start=11, end=18, hours="12", who=(VALENTINA,), labels=("Práctica",),
                 waits=(("Primer ensayo del examen", "FI", 0),)),
        DemoTask("Rendir el examen", kind="HITO", end=22, who=(VALENTINA,),
                 waits=(("Repasar lo que falló y repetir el ensayo", "FI", 0),)),
    ),
)

PORTAL = DemoProject(
    name="Portal de trámites internos",
    goal="Que pedir vacaciones o un certificado tome un minuto, sin formularios en papel.",
    method="SCRUM",
    kind="DESARROLLO",
    lead=FELIPE,
    members=(FRANCISCA, DIEGO),
    updates=(
        DemoUpdate(-17, "EN_PLAZO", "EN_PLAZO", 62,
                   "Los certificados ya se piden desde el portal. Lo próximo es ver quién falta cada semana."),
        DemoUpdate(-6, "EN_PLAZO", "EN_PLAZO", 75,
                   "El calendario de ausencias quedó en uso. Empezamos con los avisos."),
    ),
    created=-58,
    start=-56,
    end=33,
    labels=(("Vacaciones", "green"), ("Certificados", "purple"), ("Pantallas", "blue")),
    # Cinco sprints cerrados, para que la velocidad del equipo tenga qué contar.
    sprints=(
        DemoSprint(
            "Entrar al portal y ver los datos propios.", created=-57, start=-56, end=-47, capacity="16",
            tasks=(
                "Entrar al portal con la cuenta de siempre",
                "Como trabajador, quiero revisar mis datos de contacto",
                "Página de inicio con los trámites disponibles",
            ),
        ),
        DemoSprint(
            "Pedir vacaciones sin papel.", created=-47, start=-46, end=-37, capacity="16",
            tasks=(
                "Como trabajador, quiero pedir mis vacaciones",
                "Avisar a la jefatura cuando llega una solicitud",
            ),
        ),
        DemoSprint(
            "Que cada jefatura responda desde el portal.", created=-37, start=-36, end=-27, capacity="16",
            tasks=(
                "Como jefatura, quiero aprobar o rechazar una solicitud",
                "Calcular los días que le quedan a cada persona",
            ),
            late=((-33, "Una solicitud se envía dos veces al pulsar rápido"),),
        ),
        DemoSprint(
            "Certificados y medios días.", created=-27, start=-26, end=-17, capacity="18",
            tasks=(
                "Como trabajador, quiero descargar mi certificado de antigüedad",
                "Cargar los feriados del año",
                "Solicitudes de medio día",
            ),
        ),
        DemoSprint(
            "Ver quién falta cada semana.", created=-17, start=-16, end=-7, capacity="18",
            tasks=("Calendario con las ausencias del equipo",),
            late=((-12, "Los feriados se descuentan como vacaciones"),),
        ),
        DemoSprint(
            "Que ninguna solicitud quede sin respuesta.", created=-7, start=-6, end=3, capacity="18",
            tasks=(
                "Como jefatura, quiero delegar las aprobaciones cuando no estoy",
                "Pedir un permiso sin goce de sueldo",
                "Recordar lo que lleva tres días sin respuesta",
                "Textos de ayuda en cada trámite",
            ),
            late=((-3, "El calendario no muestra a quien cambió de equipo"),),
        ),
        DemoSprint(
            "Usar el portal desde el teléfono.", created=-1, start=4, end=13, capacity="18",
            tasks=(
                "Como trabajador, quiero seguir mi solicitud desde el teléfono",
                "Resumen del mes para remuneraciones",
            ),
        ),
    ),
    releases=(
        DemoRelease(
            "1.0", "Pedir las vacaciones y responderlas sin papel.", created=-57, planned=-27,
            published=-27,
            tasks=(
                "Entrar al portal con la cuenta de siempre",
                "Como trabajador, quiero revisar mis datos de contacto",
                "Página de inicio con los trámites disponibles",
                "Como trabajador, quiero pedir mis vacaciones",
                "Avisar a la jefatura cuando llega una solicitud",
                "Como jefatura, quiero aprobar o rechazar una solicitud",
                "Calcular los días que le quedan a cada persona",
                "Una solicitud se envía dos veces al pulsar rápido",
            ),
        ),
        DemoRelease(
            "1.1", "Certificados, medios días y el calendario del equipo.", created=-26, planned=-10,
            published=-7,
            tasks=(
                "Como trabajador, quiero descargar mi certificado de antigüedad",
                "Cargar los feriados del año",
                "Solicitudes de medio día",
                "Calendario con las ausencias del equipo",
                "Los feriados se descuentan como vacaciones",
            ),
        ),
        DemoRelease(
            "1.2", "Ninguna solicitud sin respuesta.", created=-3, planned=4,
            tasks=(
                "Como jefatura, quiero delegar las aprobaciones cuando no estoy",
                "Pedir un permiso sin goce de sueldo",
                "Recordar lo que lleva tres días sin respuesta",
                "Textos de ayuda en cada trámite",
                "El calendario no muestra a quien cambió de equipo",
            ),
        ),
        DemoRelease(
            "1.3", "El portal en el teléfono.", created=-1, planned=14,
            tasks=(
                "Como trabajador, quiero seguir mi solicitud desde el teléfono",
                "Resumen del mes para remuneraciones",
            ),
        ),
    ),
    tasks=(
        DemoTask("Entrar al portal con la cuenta de siempre", start=-56, end=-52, hours="5", who=(FELIPE,),
                 labels=("Pantallas",), moves=((-56, DOING), (-52, DONE))),
        DemoTask("Como trabajador, quiero revisar mis datos de contacto", kind="HISTORIA", start=-52, end=-49,
                 hours="3", who=(FRANCISCA,), labels=("Pantallas",), moves=((-52, DOING), (-49, DONE))),
        DemoTask("Página de inicio con los trámites disponibles", start=-50, end=-44, hours="5", who=(FELIPE,),
                 labels=("Pantallas",), moves=((-49, DOING), (-44, DONE))),
        DemoTask("Como trabajador, quiero pedir mis vacaciones", kind="HISTORIA", start=-46, end=-40, hours="8",
                 who=(FRANCISCA,), priority="ALTA", labels=("Vacaciones",),
                 moves=((-46, DOING), (-42, "En pruebas"), (-40, DONE))),
        DemoTask("Avisar a la jefatura cuando llega una solicitud", start=-40, end=-34, hours="3", who=(DIEGO,),
                 labels=("Vacaciones",), moves=((-39, DOING), (-34, DONE))),
        DemoTask("Como jefatura, quiero aprobar o rechazar una solicitud", kind="HISTORIA", start=-36, end=-30,
                 hours="8", who=(FRANCISCA,), priority="ALTA", labels=("Vacaciones",),
                 moves=((-36, DOING), (-32, "En pruebas"), (-30, DONE))),
        DemoTask("Calcular los días que le quedan a cada persona", start=-34, end=-28, hours="5", who=(FELIPE,),
                 labels=("Vacaciones",), moves=((-33, DOING), (-28, DONE))),
        DemoTask("Una solicitud se envía dos veces al pulsar rápido", kind="ERROR", start=-33, end=-32, hours="2",
                 who=(DIEGO,), created=-34, priority="ALTA", labels=("Pantallas",),
                 moves=((-33, DOING), (-32, DONE))),
        DemoTask("Como trabajador, quiero descargar mi certificado de antigüedad", kind="HISTORIA", start=-26,
                 end=-22, hours="5", who=(FRANCISCA,), labels=("Certificados",),
                 moves=((-26, DOING), (-22, DONE))),
        DemoTask("Cargar los feriados del año", start=-25, end=-24, hours="2", who=(DIEGO,),
                 labels=("Vacaciones",), moves=((-25, DOING), (-24, DONE))),
        DemoTask("Solicitudes de medio día", kind="MEJORA", start=-22, end=-14, hours="8", who=(FELIPE,),
                 labels=("Vacaciones",), moves=((-22, DOING), (-14, DONE)),
                 comments=((-18, FELIPE, "Cambia el cálculo de días: no alcanza a quedar en este sprint."),)),
        DemoTask("Calendario con las ausencias del equipo", kind="MEJORA", start=-16, end=-9, hours="8",
                 who=(FRANCISCA,), labels=("Pantallas",), moves=((-15, DOING), (-11, "En pruebas"), (-9, DONE))),
        DemoTask("Los feriados se descuentan como vacaciones", kind="ERROR", start=-12, end=-11, hours="3",
                 who=(FELIPE,), created=-13, priority="CRITICA", labels=("Vacaciones",),
                 moves=((-12, DOING), (-11, DONE))),
        DemoTask("Como jefatura, quiero delegar las aprobaciones cuando no estoy", kind="HISTORIA", start=-6,
                 end=-2, hours="5", who=(FRANCISCA,), labels=("Vacaciones",),
                 moves=((-6, DOING), (-4, DONE), (-3, DOING), (-2, DONE)),
                 comments=((-3, FELIPE, "La reabro: al volver, la jefatura seguía sin ver las solicitudes."),)),
        DemoTask("Pedir un permiso sin goce de sueldo", start=-5, end=-3, hours="3", who=(DIEGO,),
                 moves=((-5, DOING), (-3, DONE))),
        DemoTask("Recordar lo que lleva tres días sin respuesta", kind="MEJORA", start=-2, end=1, hours="3",
                 who=(DIEGO,), labels=("Vacaciones",), progress=(-1, 50), moves=((-2, DOING),)),
        DemoTask("Textos de ayuda en cada trámite", start=-1, end=3, hours="5", who=(FELIPE,),
                 labels=("Pantallas",), moves=((-1, DOING),)),
        DemoTask("El calendario no muestra a quien cambió de equipo", kind="ERROR", start=0, end=2, hours="2",
                 who=(FRANCISCA,), created=-4, priority="ALTA", labels=("Pantallas",)),
        DemoTask("Como trabajador, quiero seguir mi solicitud desde el teléfono", kind="HISTORIA", start=4,
                 end=9, hours="8", labels=("Pantallas",)),
        DemoTask("Resumen del mes para remuneraciones", kind="MEJORA", start=8, end=13, hours="5",
                 labels=("Vacaciones",)),
        DemoTask("Adjuntar un documento a la solicitud", kind="MEJORA", state="Por planificar", hours="3"),
        DemoTask("Certificado con la firma de la gerencia", state="Por planificar", hours="5",
                 labels=("Certificados",)),
        DemoTask("Encuesta para saber qué trámite falta", state="Por planificar"),
    ),
)

DEMO_PROJECTS = (RENEWAL, NETWORK, INVENTORY, CERTIFICATION, PORTAL)

DEMO_TICKET_TASKS = (
    DemoTicketTask("switch-piso-2-caido", "Revisar la fuente de poder del switch", VALENTINA, -1, done=True),
    DemoTicketTask("switch-piso-2-caido", "Conseguir un switch de reemplazo", DIEGO, 1),
    DemoTicketTask("migracion-servidor-archivos", "Copiar las carpetas de Finanzas", DIEGO, 0, done=True),
    DemoTicketTask("migracion-servidor-archivos", "Revisar los permisos con cada área", VALENTINA, 2),
    DemoTicketTask("migracion-servidor-archivos", "Apagar el servidor antiguo", DIEGO, 5),
)
