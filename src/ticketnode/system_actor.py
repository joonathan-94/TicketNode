"""El sistema como autor de un cambio en un proyecto (docs/06, RN-252).

Las reglas y las tareas que se repiten usan los mismos servicios que las personas, y reciben esto
donde aquellas pasan su cuenta. En el historial queda «Sistema», con la regla o la tarea que lo
originó; las columnas que exigen una cuenta (quién creó, quién asignó) guardan la de quien la definió.
"""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class SystemActor:
    # La cuenta de quien definió la regla o la tarea.
    id: int
    # Cómo se le nombra en un aviso: «La regla «Avisar lo urgente»».
    name: str
    # Lo que se guarda en el contexto de cada evento del historial.
    context: dict = field(default_factory=dict)
    # Quien hizo el cambio que lo puso en marcha: lo ve en la pantalla y no se le avisa.
    cause_id: int | None = None
    # La cadena de reglas en la que actúa (`tasks/automation.py`).
    chain: object | None = None
