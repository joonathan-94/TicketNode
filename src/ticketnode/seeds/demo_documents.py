"""Los documentos y los registros de los proyectos de demostración (solo desarrollo).

Los carga `seed-demo-projects`. Los días se cuentan como en `demo_projects_data.py`: hábiles y desde
el de la carga. Solo `review` va siempre desde hoy, porque una revisión no puede ser de un día que ya
pasó.
"""

from dataclasses import dataclass, field

from .demo_projects_data import (
    DIEGO,
    FELIPE,
    FRANCISCA,
    INVENTORY,
    MARCELA,
    MATIAS,
    NETWORK,
    PORTAL,
    RENEWAL,
    VALENTINA,
)


@dataclass(frozen=True)
class DemoDocument:
    day: int
    who: str
    kind: str
    title: str
    content: str
    # Lo que alguien cambió después: el día, quién, qué decía y qué dice.
    edits: tuple[tuple[int, str, str, str], ...] = ()


@dataclass(frozen=True)
class DemoRaid:
    """Algo del registro. `closed` es el día, quién lo cerró, en qué quedó y qué pasó."""

    day: int
    who: str
    kind: str
    title: str
    answer: str
    detail: str | None = None
    odds: int | None = None
    impact: int | None = None
    owner: str | None = None
    review: int | None = None
    closed: tuple[int, str, str, str] | None = None


@dataclass(frozen=True)
class DemoPapers:
    documents: tuple[DemoDocument, ...] = ()
    register: tuple[DemoRaid, ...] = field(default=())


DEMO_PAPERS = {
    RENEWAL.name: DemoPapers(
        documents=(
            DemoDocument(
                -19, MATIAS, "ACTA", "Reunión de partida",
                "## Quiénes estuvieron\n"
                "- Marcela Rojas\n- Matías Fuentes\n- Diego Soto\n- Felipe Araya\n\n"
                "## Qué se habló\n"
                "- Hay equipos que ya cumplieron su vida útil en las dos sucursales.\n"
                "- Nadie puede quedar sin computador en horario de atención.\n\n"
                "## Acuerdos\n"
                "1. Matías define qué modelo recibe cada área.\n"
                "2. Marcela pide la aprobación del presupuesto.\n"
                "3. **Antes de cambiar un equipo se respaldan sus archivos**, sin excepciones.",
            ),
            DemoDocument(
                -6, DIEGO, "MANUAL", "Cómo cambiar un equipo, paso a paso",
                "Para que cada cambio se haga igual, lo haga quien lo haga.\n\n"
                "## Antes de ir\n"
                "- Acordar la hora con la persona: el cambio toma cerca de una hora.\n"
                "- Llevar el equipo nuevo con los programas de su área ya instalados.\n\n"
                "## El cambio\n"
                "1. Respaldar los archivos del equipo antiguo en el disco de traspaso.\n"
                "2. Conectar el equipo nuevo e iniciar sesión con la persona.\n"
                "3. Copiar los archivos y abrir dos o tres con ella.\n"
                "4. Probar la impresora y el sistema de ventas.\n\n"
                "## Después\n"
                "- Registrar la devolución y la entrega en la ficha de cada equipo.",
                edits=(
                    (
                        -3, FELIPE,
                        "- Registrar la devolución y la entrega en la ficha de cada equipo.",
                        (
                            "- Registrar la devolución y la entrega en la ficha de cada equipo.\n"
                            "- Guardar el respaldo **30 días** antes de borrar el disco."
                        ),
                    ),
                ),
            ),
        ),
        register=(
            DemoRaid(
                -19, MATIAS, "RIESGO", "Que el proveedor no cumpla el plazo de entrega",
                "Pedir los equipos en dos partes y confirmar la fecha cada semana.",
                odds=2, impact=3, owner=MARCELA,
                closed=(-3, MARCELA, "OCURRIDO",
                        "Avisaron que los notebooks de Ventas y Bodega llegan más tarde de lo prometido."),
            ),
            DemoRaid(
                -18, DIEGO, "RIESGO", "Que alguien pierda archivos al cambiar de equipo",
                "Respaldar siempre antes del cambio y guardar el disco antiguo 30 días.",
                odds=1, impact=3, owner=DIEGO, review=4,
            ),
            DemoRaid(
                -16, MARCELA, "DECISION", "Comprar los equipos en vez de arrendarlos",
                "En cuatro años sale más barato y ya tenemos cómo mantenerlos. También se miró "
                "arrendar y comprar equipos reacondicionados.",
                closed=(-16, MARCELA, "TOMADO", ""),
            ),
            DemoRaid(
                -12, FELIPE, "SUPUESTO", "Los monitores actuales sirven con los equipos nuevos",
                "Probar un notebook con un monitor de cada modelo.",
                detail="Si no, hay que comprar adaptadores para la sucursal completa.",
                owner=FELIPE, review=0,
            ),
            DemoRaid(
                -3, MARCELA, "PROBLEMA", "Los notebooks llegan más tarde de lo prometido",
                "Empezar por Contabilidad, que ya tiene su equipo, mientras llega el resto.",
                impact=3, owner=MARCELA, review=2,
            ),
        ),
    ),
    NETWORK.name: DemoPapers(
        documents=(
            DemoDocument(
                -20, VALENTINA, "MANUAL", "Qué hacer si se corta la red de la bodega",
                "## Primero\n"
                "1. Mirar si las luces del switch del gabinete están encendidas.\n"
                "2. Probar con otro equipo conectado por cable.\n"
                "3. Si no hay luces, revisar el enchufe y la regleta.\n\n"
                "## Si sigue sin red\n"
                "- Avisar a Diego o a Valentina con la hora del corte.\n"
                "- **No desconectar cables del gabinete**: están rotulados y en orden.",
            ),
        ),
        register=(
            DemoRaid(
                -10, DIEGO, "RIESGO", "Que el cambio del switch deje sin red a la bodega",
                "Hacerlo fuera del horario de despacho y tener el switch antiguo listo para volver.",
                odds=2, impact=2, owner=DIEGO, review=1,
            ),
            DemoRaid(
                -8, MARCELA, "DECISION", "Si la red de visitas tendrá su propio enlace",
                "Falta el precio del proveedor. La otra opción es separarla dentro del mismo enlace.",
                owner=VALENTINA, review=5,
            ),
        ),
    ),
    INVENTORY.name: DemoPapers(
        documents=(
            DemoDocument(
                -24, FRANCISCA, "ESPECIFICACION", "Qué debe hacer el inventario",
                "## Qué se necesita\n"
                "Saber qué hay en la bodega y en qué estante, sin abrir la planilla.\n\n"
                "## Cómo debe funcionar\n"
                "- Se busca por nombre o por código.\n"
                "- Las entradas y salidas se registran con la pistola lectora.\n"
                "- Una salida nunca puede dejar un producto bajo cero.\n\n"
                "## Qué queda fuera\n"
                "- Los precios y las compras.\n\n"
                "## Cómo sabremos que está listo\n"
                "- La bodega trabaja una semana completa sin la planilla.",
                edits=(
                    (
                        -10, FELIPE,
                        "- Se busca por nombre o por código.",
                        "- Se busca por nombre o por código, **también si empieza con cero**.",
                    ),
                ),
            ),
        ),
        register=(
            DemoRaid(
                -22, FRANCISCA, "SUPUESTO", "La planilla de la bodega está al día",
                "Contar tres estantes y compararlos con la planilla.",
                owner=FELIPE,
                closed=(-15, FELIPE, "DESCARTADO",
                        "Faltaban 14 productos de 90. Se contó la bodega completa antes de cargarla."),
            ),
            DemoRaid(
                -9, FELIPE, "RIESGO", "Que la bodega siga usando la planilla en paralelo",
                "Acompañar a la bodega la primera semana y dejar la planilla solo para leer.",
                odds=3, impact=2, owner=FRANCISCA, review=6,
            ),
        ),
    ),
    PORTAL.name: DemoPapers(
        documents=(
            DemoDocument(
                -50, FELIPE, "ESPECIFICACION", "Cómo se piden las vacaciones",
                "## Cómo debe funcionar\n"
                "1. La persona elige los días y ve cuántos le quedan.\n"
                "2. Su jefatura aprueba o rechaza, y siempre dice por qué.\n"
                "3. La persona recibe un aviso dentro del portal.\n\n"
                "## Qué queda fuera\n"
                "- Los permisos sin goce de sueldo.",
            ),
        ),
        register=(
            DemoRaid(
                -45, FELIPE, "DECISION", "Los certificados se generan en PDF dentro del portal",
                "Así no dependen de otro programa ni de que alguien los envíe. Se descartó mandarlos "
                "por correo.",
                closed=(-45, FELIPE, "TOMADO", ""),
            ),
            DemoRaid(
                -12, FRANCISCA, "RIESGO", "Que los saldos de vacaciones no coincidan con los de sueldos",
                "Comparar los saldos de diez personas con la planilla de sueldos cada mes.",
                odds=2, impact=3, owner=FRANCISCA, review=3,
            ),
        ),
    ),
}
