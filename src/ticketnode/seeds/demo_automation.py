"""Las reglas y las tareas que se repiten de los proyectos de demostración (solo desarrollo).

Los carga `seed-demo-projects`. Los días se cuentan como en `demo_projects_data.py`: hábiles y desde
el de la carga.
"""

from dataclasses import dataclass, field

from .demo_projects_data import (
    DIEGO,
    FRANCISCA,
    INVENTORY,
    MARCELA,
    MATIAS,
    NETWORK,
    RENEWAL,
    VALENTINA,
)


@dataclass(frozen=True)
class DemoRule:
    """Una regla. `when`, `only` y `then` van como en su formulario, con nombres en lugar de
    números. `since` es el día desde el que está encendida; None, apagada."""

    day: int
    who: str
    name: str
    when: str
    then: dict[str, str]
    only: dict[str, str] = field(default_factory=dict)
    since: int | None = None


@dataclass(frozen=True)
class DemoRecurring:
    """Una tarea que se repite. Las que tocaban antes de hoy ya se crearon y, menos la última, se
    hicieron."""

    day: int
    who: str
    title: str
    text: str
    cadence: dict[str, object]
    days: int
    to: tuple[str, ...]
    labels: tuple[str, ...] = ()
    priority: str | None = None
    paused: bool = False


@dataclass(frozen=True)
class DemoAutomation:
    rules: tuple[DemoRule, ...] = ()
    recurring: tuple[DemoRecurring, ...] = ()


DEMO_AUTOMATION = {
    NETWORK.name: DemoAutomation(
        rules=(
            DemoRule(
                -22, MARCELA, "Contar lo que se cierra de seguridad",
                when="CATEGORIA:HECHA",
                only={"condicion_etiqueta": "Seguridad"},
                then={"accion_aviso": "GESTION"},
                since=-22,
            ),
            # Desde hoy: las que ya estaban atrasadas no avisan todas juntas.
            DemoRule(
                -3, MARCELA, "Avisar lo urgente que vence",
                when="VENCIDA",
                only={"condicion_prioridad": "ALTA"},
                then={"accion_aviso": "GESTION"},
                since=0,
            ),
        ),
        recurring=(
            DemoRecurring(
                -20, MARCELA, "Revisar los respaldos de los equipos de red",
                "Comprobar que cada switch y cada punto de acceso tenga su respaldo de la semana, y "
                "restaurar uno al azar en el equipo de pruebas.",
                {"frecuencia": "SEMANAL", "cada": "1", "dias_semana": [1]},
                days=3, to=(VALENTINA,), labels=("Seguridad",), priority="MEDIA",
            ),
            DemoRecurring(
                -2, VALENTINA, "Actualizar los puntos de acceso",
                "Leer las notas de la versión antes de instalarla, y empezar por el de la sala de "
                "reuniones.",
                {"frecuencia": "MENSUAL", "cada": "3", "dia_mes": "15"},
                days=5, to=(VALENTINA, DIEGO), labels=("Wifi",),
            ),
        ),
    ),
    INVENTORY.name: DemoAutomation(
        rules=(
            DemoRule(
                -6, FRANCISCA, "Los errores, al próximo sprint",
                when="DESDE_TICKET",
                only={"condicion_tipo": "ERROR"},
                then={"accion_sprint": "PROXIMO", "accion_aviso": "GESTION"},
                since=-6,
            ),
        ),
    ),
    RENEWAL.name: DemoAutomation(
        # Apagada: su página muestra qué haría.
        rules=(
            DemoRule(
                -4, MATIAS, "Lo comprado, a instalar",
                when="CATEGORIA:HECHA",
                only={"condicion_etiqueta": "Compras"},
                then={"accion_etiqueta": "Instalación", "accion_responsable": DIEGO,
                      "accion_aviso": "SEGUIDORES"},
            ),
        ),
        recurring=(
            DemoRecurring(
                -5, DIEGO, "Preguntar al proveedor por los despachos",
                "Pedir el número de seguimiento de lo que ya salió.",
                {"frecuencia": "SEMANAL", "cada": "1", "dias_semana": [2, 4]},
                days=0, to=(DIEGO,), labels=("Espera proveedor",), paused=True,
            ),
        ),
    ),
}
