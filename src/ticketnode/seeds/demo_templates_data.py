"""Las plantillas de proyecto de demostración: trabajos que un equipo de TI repite.

Cada tarea es un `DemoTask`, como en los proyectos de demostración, pero aquí sus días se cuentan
desde el inicio: 0 es el primer día laboral. Una fase no los lleva: salen de sus tareas.
"""

from dataclasses import dataclass

from .demo_projects_data import DemoTask as Task


@dataclass(frozen=True)
class DemoTemplate:
    name: str
    description: str
    method: str
    labels: tuple[tuple[str, str], ...] = ()
    # Nombre, tipo y, en una lista, sus opciones.
    fields: tuple[tuple[str, str, tuple[str, ...]], ...] = ()
    # Nombre, categoría, tono y límite; si no los dice, los de su forma de trabajo.
    states: tuple[tuple[str, str, str, int | None], ...] = ()
    tasks: tuple[Task, ...] = ()


def after(title: str, kind: str = "FI", days: int = 0) -> tuple[str, str, int]:
    return (title, kind, days)


RENEWAL = DemoTemplate(
    "Renovación de equipos",
    "Inventario, compra, instalación y baja de los antiguos. Después se puede agregar una tarea "
    "por cada equipo.",
    "CLASICO",
    labels=(("Compras", "purple"), ("Instalación", "blue"), ("Espera proveedor", "amber")),
    fields=(("Proveedor", "TEXTO", ()), ("Costo", "NUMERO", ()), ("Entrega", "FECHA", ())),
    tasks=(
        Task("Preparación", kind="ENTREGABLE", children=(
            Task("Revisar qué equipos cumplieron su vida útil", 0, 1, hours="8",
                 steps=(("Revisar el inventario de activos", False), ("Confirmar con cada jefatura", False))),
            Task("Definir el modelo para cada área", 2, 3, hours="6",
                 waits=(after("Revisar qué equipos cumplieron su vida útil"),)),
            Task("Presupuesto aprobado", None, 4, kind="HITO",
                 waits=(after("Definir el modelo para cada área"),)),
        )),
        Task("Compra", kind="ENTREGABLE", children=(
            Task("Pedir tres cotizaciones", 5, 6, hours="4", labels=("Compras",),
                 waits=(after("Presupuesto aprobado"),)),
            Task("Comprar los equipos", 7, 11, labels=("Compras", "Espera proveedor"),
                 waits=(after("Pedir tres cotizaciones"),)),
        )),
        Task("Instalación", kind="ENTREGABLE", children=(
            Task("Preparar la imagen con los programas", 9, 12, hours="12", labels=("Instalación",),
                 waits=(after("Comprar los equipos", "II", 2),),
                 steps=(("Sistema y controladores", False), ("Programas de cada área", False),
                        ("Probar en un equipo limpio", False))),
            Task("Respaldar los archivos de cada persona", 12, 13, labels=("Instalación",),
                 waits=(after("Comprar los equipos"),)),
            Task("Entregar los equipos nuevos", 14, 17, labels=("Instalación",),
                 waits=(after("Preparar la imagen con los programas"),
                        after("Respaldar los archivos de cada persona"))),
            Task("Acompañar a cada persona el primer día", 14, 18,
                 waits=(after("Entregar los equipos nuevos", "II"),)),
        )),
        Task("Cierre", kind="ENTREGABLE", children=(
            Task("Borrar los discos y dar de baja los antiguos", 18, 19,
                 waits=(after("Entregar los equipos nuevos"),)),
            Task("Equipos renovados", None, 19, kind="HITO",
                 waits=(after("Borrar los discos y dar de baja los antiguos"),
                        after("Acompañar a cada persona el primer día"))),
        )),
    ),
)

SERVER = DemoTemplate(
    "Migración de un servidor",
    "Preparar, copiar, probar y cambiar, con vuelta atrás.",
    "CLASICO",
    labels=(("Riesgo", "orange"), ("Con corte", "purple")),
    tasks=(
        Task("Preparar", kind="ENTREGABLE", children=(
            Task("Anotar qué servicios usa cada área", 0, 1, hours="6"),
            Task("Instalar y asegurar el servidor nuevo", 1, 3, hours="16",
                 waits=(after("Anotar qué servicios usa cada área", "II", 1),)),
            Task("Escribir el plan de vuelta atrás", 2, 3, hours="4", labels=("Riesgo",),
                 waits=(after("Anotar qué servicios usa cada área"),)),
            Task("Servidor listo", None, 3, kind="HITO",
                 waits=(after("Instalar y asegurar el servidor nuevo"),)),
        )),
        Task("Copiar y probar", kind="ENTREGABLE", children=(
            Task("Copiar los datos por primera vez", 4, 5, waits=(after("Servidor listo"),)),
            Task("Probar con una persona de cada área", 6, 7,
                 waits=(after("Copiar los datos por primera vez"),)),
            Task("Pruebas aprobadas", None, 7, kind="HITO",
                 waits=(after("Probar con una persona de cada área"),)),
        )),
        Task("Cambiar", kind="ENTREGABLE", children=(
            Task("Avisar el corte a todo el personal", 6, 6, labels=("Con corte",)),
            Task("Copiar lo último y cambiar de servidor", 8, 8, priority="ALTA",
                 labels=("Con corte", "Riesgo"),
                 waits=(after("Pruebas aprobadas"), after("Escribir el plan de vuelta atrás"),
                        after("Avisar el corte a todo el personal", "FI", 1))),
            Task("Vigilar los primeros días", 9, 10,
                 waits=(after("Copiar lo último y cambiar de servidor"),)),
            Task("Servidor antiguo apagado", None, 11, kind="HITO",
                 waits=(after("Vigilar los primeros días"),)),
        )),
    ),
)

BRANCH = DemoTemplate(
    "Apertura de una sucursal",
    "Red, equipos, cuentas y capacitación antes del primer día.",
    "CLASICO",
    labels=(("Red", "blue"), ("Equipos", "slate"), ("Personas", "purple"), ("Proveedor", "amber")),
    fields=(("Proveedor", "TEXTO", ()), ("Costo", "NUMERO", ())),
    tasks=(
        Task("Planificación", kind="ENTREGABLE", children=(
            Task("Visitar el local y dibujar el plano de red", 0, 1, labels=("Red",)),
            Task("Contar puestos, equipos y teléfonos", 1, 2, labels=("Equipos",)),
            Task("Presupuesto aprobado", None, 4, kind="HITO",
                 waits=(after("Visitar el local y dibujar el plano de red"),
                        after("Contar puestos, equipos y teléfonos"))),
        )),
        Task("Red e internet", kind="ENTREGABLE", children=(
            Task("Contratar el enlace de internet", 5, 14, labels=("Red", "Proveedor"),
                 priority="ALTA", waits=(after("Presupuesto aprobado"),)),
            Task("Pasar el cableado y rotularlo", 5, 9, labels=("Red",),
                 waits=(after("Presupuesto aprobado"),)),
            Task("Montar el gabinete, el switch y el wifi", 10, 12, labels=("Red",),
                 waits=(after("Pasar el cableado y rotularlo"),)),
            Task("Red funcionando", None, 15, kind="HITO",
                 waits=(after("Contratar el enlace de internet"),
                        after("Montar el gabinete, el switch y el wifi"))),
        )),
        Task("Equipos", kind="ENTREGABLE", children=(
            Task("Comprar computadores, impresoras y teléfonos", 5, 14,
                 labels=("Equipos", "Proveedor"), waits=(after("Presupuesto aprobado"),)),
            Task("Registrar los equipos en el inventario", 15, 16, labels=("Equipos",),
                 waits=(after("Comprar computadores, impresoras y teléfonos"),)),
            Task("Instalar los puestos de trabajo", 17, 22, labels=("Equipos",),
                 waits=(after("Registrar los equipos en el inventario"), after("Red funcionando"))),
            Task("Puestos listos", None, 22, kind="HITO",
                 waits=(after("Instalar los puestos de trabajo"),)),
        )),
        Task("Personas", kind="ENTREGABLE", children=(
            Task("Crear las cuentas y los permisos", 20, 22, labels=("Personas",)),
            Task("Capacitar al equipo de la sucursal", 23, 27, labels=("Personas",),
                 waits=(after("Puestos listos"), after("Crear las cuentas y los permisos"))),
            Task("Ensayar un día completo de trabajo", 28, 29, labels=("Personas",),
                 waits=(after("Capacitar al equipo de la sucursal"),)),
        )),
        Task("Apertura", kind="HITO", end=30,
             waits=(after("Ensayar un día completo de trabajo"),)),
        Task("Acompañar la primera semana", 31, 34, labels=("Personas",),
             waits=(after("Apertura"),)),
    ),
)

MOVE = DemoTemplate(
    "Mudanza de oficina",
    "Desconectar, trasladar y volver a conectar sin perder un día de trabajo.",
    "CLASICO",
    labels=(("Antes", "slate"), ("Traslado", "orange"), ("Después", "blue")),
    tasks=(
        Task("Antes del traslado", kind="ENTREGABLE", children=(
            Task("Fotografiar y rotular cada puesto", 0, 2, labels=("Antes",)),
            Task("Pedir el traslado del enlace de internet", 0, 9, labels=("Antes",), priority="ALTA"),
            Task("Preparar la red del lugar nuevo", 5, 9, labels=("Antes",)),
            Task("Respaldar los servidores y los equipos críticos", 8, 9, labels=("Antes",)),
        )),
        Task("Traslado", kind="ENTREGABLE", children=(
            Task("Desconectar y embalar", 10, 10, labels=("Traslado",),
                 waits=(after("Fotografiar y rotular cada puesto"),
                        after("Respaldar los servidores y los equipos críticos"))),
            Task("Trasladar los equipos", 11, 11, labels=("Traslado",),
                 waits=(after("Desconectar y embalar"),)),
            Task("Conectar y probar cada puesto", 11, 12, labels=("Traslado",),
                 waits=(after("Trasladar los equipos", "II"), after("Preparar la red del lugar nuevo"),
                        after("Pedir el traslado del enlace de internet"))),
            Task("Oficina funcionando", None, 12, kind="HITO",
                 waits=(after("Conectar y probar cada puesto"),)),
        )),
        Task("Después del traslado", kind="ENTREGABLE", children=(
            Task("Atender los problemas de los primeros días", 13, 14, labels=("Después",),
                 waits=(after("Oficina funcionando"),)),
            Task("Actualizar la ubicación en el inventario", 13, 13, labels=("Después",),
                 waits=(after("Oficina funcionando"),)),
        )),
    ),
)

SOFTWARE = DemoTemplate(
    "Desarrollo de software",
    "Los estados de revisión y pruebas, los tipos y las etiquetas listos, con las primeras tareas.",
    "SCRUM",
    states=(
        ("Por planificar", "SIN_EMPEZAR", "slate", None),
        ("Por hacer", "POR_HACER", "purple", None),
        ("En curso", "EN_CURSO", "blue", None),
        ("En revisión", "EN_CURSO", "orange", None),
        ("En pruebas", "EN_CURSO", "amber", None),
        ("Hecha", "HECHA", "green", None),
        ("Cancelada", "CANCELADA", "gray", None),
    ),
    labels=(("Interfaz", "purple"), ("Datos", "blue"), ("Seguridad", "orange"), ("Deuda técnica", "slate")),
    fields=(("Módulo", "TEXTO", ()), ("Navegador", "LISTA", ("Edge", "Chrome", "Firefox", "Todos"))),
    tasks=(
        Task("Preparar el proyecto", kind="EPICA", children=(
            Task("Crear el repositorio y las reglas de revisión", hours="2"),
            Task("Preparar el entorno de pruebas", hours="3"),
            Task("Acordar cuándo una tarea está terminada", hours="1"),
        )),
        Task("Primera versión", kind="EPICA", children=(
            Task("Iniciar sesión", kind="HISTORIA", hours="5", labels=("Seguridad",),
                 steps=(("Usuario y contraseña", False), ("Mensaje de error claro", False),
                        ("Bloqueo por intentos fallidos", False))),
            Task("Ver la lista principal", kind="HISTORIA", hours="5", labels=("Interfaz",)),
            Task("Buscar y filtrar", kind="HISTORIA", hours="3", labels=("Interfaz", "Datos")),
            Task("Publicar la primera versión", hours="2"),
        )),
    ),
)

IMPROVEMENT = DemoTemplate(
    "Mejora continua",
    "Un tablero con límites y las etiquetas habituales de soporte.",
    "KANBAN",
    states=(
        ("Ideas", "SIN_EMPEZAR", "slate", None),
        ("Por hacer", "POR_HACER", "purple", None),
        ("En curso", "EN_CURSO", "blue", 3),
        ("En prueba", "EN_CURSO", "amber", 2),
        ("Hecha", "HECHA", "green", None),
        ("Cancelada", "CANCELADA", "gray", None),
    ),
    labels=(("Hardware", "slate"), ("Software", "blue"), ("Red", "purple"), ("Capacitación", "green"), ("Urgente", "orange")),
)

DEMO_TEMPLATES = (RENEWAL, SERVER, BRANCH, MOVE, SOFTWARE, IMPROVEMENT)
