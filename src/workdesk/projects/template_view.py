"""Lo que las pantallas muestran de una plantilla: sus cifras, la miniatura de su cronograma y sus
tareas (docs/06, RN-209). Los días son laborales y se cuentan desde el inicio del proyecto."""

from dataclasses import dataclass

from ..extensions import db
from ..models import PlantillaProyecto, TaskCategory, TipoTarea
from ..models.tipo_tarea import MILESTONE_CODE
from ..tasks.dependencies import PHRASES, wait_text
from .template_content import Content, TemplateTask, parse

# La miniatura, en las unidades de su dibujo.
THUMB_WIDTH, THUMB_HEIGHT = 390, 86
THUMB_MARGIN, THUMB_BAR, THUMB_ROW = 14, 8, 15
THUMB_ROWS = 5
# Un color por fase, solo para distinguirlas de un vistazo.
PHASE_TONES = ("blue", "purple", "slate", "orange", "green")


@dataclass(frozen=True)
class ThumbBar:
    x: float
    y: float
    width: float
    tone: str
    milestone: bool = False


@dataclass(frozen=True)
class TemplateRow:
    """Una tarea como se lee en el detalle."""

    task: TemplateTask
    level: int
    kind: TipoTarea | None
    milestone: bool
    span: tuple[int, int] | None
    waits: list[str]

    @property
    def when(self) -> str:
        if self.span is None:
            return "Sin fechas"

        first, last = (day + 1 for day in self.span)

        return f"Día {first}" if first == last else f"Días {first} a {last}"


class TemplateView:
    """Una plantilla con su contenido ya leído. `kinds` son los tipos de tarea, por id."""

    def __init__(self, template: PlantillaProyecto, kinds: dict[int, TipoTarea]) -> None:
        self.template = template
        self.content: Content = parse(template.estructura)
        self._kinds = kinds
        self.days = self.content.days
        self.milestones = sum(map(self._is_milestone, self.content.tareas))
        self.tasks = len(self.content.tareas) - self.milestones

    def _is_milestone(self, task: TemplateTask) -> bool:
        kind = self._kinds.get(task.tipo_id)

        return kind is not None and kind.codigo == MILESTONE_CODE

    @property
    def rows(self) -> list[TemplateRow]:
        tasks = self.content.tareas
        waits: dict[int, list[str]] = {}

        for link in self.content.dependencias:
            waits.setdefault(link.despues, []).append(
                f"{PHRASES[link.tipo][0]} «{tasks[link.antes].titulo}»{wait_text(link.dias_espera)}"
            )

        return [
            TemplateRow(
                task, level, self._kinds.get(task.tipo_id), self._is_milestone(task), span,
                waits.get(index, []),
            )
            for index, (task, level, span) in enumerate(
                zip(tasks, self.content.levels(), self.content.spans(), strict=True)
            )
        ]

    @property
    def thumbnail(self) -> list[ThumbBar]:
        """Las fases en el tiempo o, si no hay fechas, los estados por los que pasa una tarea."""
        return self._dated_bars() if self.days else self._state_bars()

    def _dated_bars(self) -> list[ThumbBar]:
        rows = [
            (span, self._is_milestone(task))
            for task, span in zip(self.content.tareas, self.content.spans(), strict=True)
            if span is not None and task.dentro_de is None
        ]
        scale = (THUMB_WIDTH - 2 * THUMB_MARGIN) / self.days
        phases = _spread(rows, THUMB_ROWS)

        return [
            ThumbBar(
                # Un hito es el final de su día.
                round(THUMB_MARGIN + (end + 1 if milestone else start) * scale - (THUMB_BAR if milestone else 0), 1),
                _row_y(index, len(phases)),
                round(max((end - start + 1) * scale, THUMB_BAR), 1),
                PHASE_TONES[index % len(PHASE_TONES)],
                milestone,
            )
            for index, ((start, end), milestone) in enumerate(phases)
        ]

    def _state_bars(self) -> list[ThumbBar]:
        states = _spread(
            [s for s in self.content.estados if s.categoria != TaskCategory.CANCELADA], THUMB_ROWS
        )
        step = (THUMB_WIDTH - 2 * THUMB_MARGIN) / len(states)

        return [
            ThumbBar(
                round(THUMB_MARGIN + index * step, 1),
                _row_y(index, len(states)),
                round(step * 0.75, 1),
                state.tono,
            )
            for index, state in enumerate(states)
        ]


def _row_y(index: int, count: int) -> float:
    """El alto de una fila, con todas centradas en la miniatura."""
    height = (count - 1) * THUMB_ROW + THUMB_BAR

    return (THUMB_HEIGHT - height) / 2 + index * THUMB_ROW


def _spread(items: list, count: int) -> list:
    """Como mucho `count`, repartidos: el primero, el último y algunos entre medio."""
    if len(items) <= count:
        return items

    return [items[round(i * (len(items) - 1) / (count - 1))] for i in range(count)]


def views_of(templates: list[PlantillaProyecto]) -> list[TemplateView]:
    kinds = {kind.id: kind for kind in db.session.scalars(db.select(TipoTarea))}

    return [TemplateView(template, kinds) for template in templates]


def view_of(template: PlantillaProyecto) -> TemplateView:
    return views_of([template])[0]
