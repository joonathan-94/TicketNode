"""Mover, alargar y unir las barras del Gantt en un navegador de verdad (docs/06, RN-206; docs/11,
41.1 quater). Las reglas que decide el servidor están en `test_task_scheduling.py` y
`test_task_dependencies.py`: aquí se prueba que cada gesto pide lo que muestra."""

import random
import re
from datetime import date

import pytest

from src.ticketnode.extensions import db
from src.ticketnode.models import DependencyType, Tarea, TareaDependencia, TaskCategory
from src.ticketnode.tasks.progress import TaskNode
from src.ticketnode.tasks.schedule import Schedule, Span
from src.ticketnode.tasks.workdays import ONE_DAY
from tests import test_browser, test_browser_gantt
from tests.test_browser import (
    enter,
    expect,
    horizontal_overflow,
    inspect,
    open_page,
    visit,
)
from tests.test_browser_gantt import bar, middle_of, option, row, settled
from tests.test_pages_smoke import ROLE_USERS
from tests.test_schedule import invented, slipped, workdays

browser = test_browser.browser
live_server = test_browser.live_server
plan = test_browser_gantt.plan
visitor = test_browser_gantt.visitor

EPOCH = date(1970, 1, 1)


def dates_of(app, number) -> tuple[date | None, date | None]:
    """Las que están guardadas."""
    with app.app_context():
        task = db.session.scalar(db.select(Tarea).where(Tarea.public_id == int(number)))

        return task.fecha_inicio, task.fecha_fin


def change(app, number, **values):
    with app.app_context():
        task = db.session.scalar(db.select(Tarea).where(Tarea.public_id == int(number)))

        for name, value in values.items():
            setattr(task, name, value)

        db.session.commit()


def links_of(app, number) -> dict[str, tuple[str, int]]:
    """Lo que espera una tarea: el número de cada una, con su tipo y sus días."""
    with app.app_context():
        task = db.session.scalar(db.select(Tarea).where(Tarea.public_id == int(number)))

        return {
            str(link.predecesora.public_id): (str(link.tipo), link.dias_espera)
            for link in db.session.scalars(
                db.select(TareaDependencia).where(
                    TareaDependencia.sucesora_id == task.id, TareaDependencia.fecha_fin.is_(None)
                )
            )
        }


def later(day, count) -> date:
    """Tantos días laborales después, sin feriados: la demostración no tiene ninguno."""
    clock = workdays()

    return clock.starting(clock.moved(day, count)) if count >= 0 else clock.moved(day, count)


def shape(page, number) -> dict:
    return bar(page, number).locator(".gantt-bar__box").first.bounding_box()


def day_width(page) -> float:
    return {"Días": 30, "Semanas": 15, "Meses": 5.2}[
        page.locator('[data-gantt-set="scale"] [aria-pressed="true"]').inner_text()
    ]


def bring(page, number):
    """Deja la barra entera a la vista."""
    page.evaluate(
        """(number) => {
            const scroll = document.querySelector(".gantt__scroll");
            const bar = document.querySelector(`[data-bar="${number}"] .gantt-bar__box`);
            const list = document.querySelector(".gantt__table").getBoundingClientRect();
            const { left, right } = bar.getBoundingClientRect();
            bar.scrollIntoView({ block: "nearest", inline: "nearest", behavior: "instant" });
            if (left < list.right + 40 || right > scroll.getBoundingClientRect().right - 60) {
                scroll.scrollBy({ left: bar.getBoundingClientRect().left - list.right - 200, behavior: "instant" });
            }
        }""",
        number,
    )


def at_rest(page, number):
    """Espera a que la barra quede quieta: la página puede estar desplazándose con suavidad."""
    page.evaluate(
        """async (number) => {
            const place = () => {
                const { x, y } = document.querySelector(`[data-bar="${number}"] .gantt-bar__box`).getBoundingClientRect();
                return `${x} ${y}`;
            };
            let last = place();
            for (let still = 0, tries = 0; still < 5 && tries < 300; tries += 1) {
                await new Promise(requestAnimationFrame);
                const now = place();
                still = now === last ? still + 1 : 0;
                last = now;
            }
        }""",
        number,
    )


def take(page, number, *, edge=None, dot=None):
    """Toma una barra, una de sus orillas o uno de sus círculos. Devuelve dónde quedó el puntero."""
    part = f'[data-edge="{edge}"]' if edge else f'[data-dot="{dot}"] .gantt-dot__hit' if dot else ""
    # Primero, que termine de renovarse la vista: lo que se tome antes desaparece.
    expect(page.locator("[data-live]")).not_to_have_attribute("aria-busy", "true")
    settled(page)
    bring(page, number)
    at_rest(page, number)
    box = shape(page, number)
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    page.mouse.move(x - 1, y)
    page.mouse.move(x, y)
    expect(page.locator(f'[data-handles="{number}"]')).to_be_attached()

    if part:
        # Se vuelven a dibujar con cada cambio: puede desaparecer justo mientras se mide.
        for _ in range(20):
            if box := page.locator(f'[data-handles="{number}"] {part}').bounding_box():
                break
            page.wait_for_timeout(50)

        x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        page.mouse.move(x, y)

    page.mouse.down()

    return x, y


def drag(page, number, days, *, edge=None, drop=True):
    x, y = take(page, number, edge=edge)
    to = x + days * day_width(page)
    page.mouse.move((x + to) / 2, y, steps=3)
    page.mouse.move(to, y, steps=3)
    if drop:
        page.mouse.up()


def join(page, number, side, other, onto):
    """Une dos: desde el círculo `side` de una hasta el inicio (I) o el término (F) de la otra."""
    take(page, number, dot=side)

    # Cerca de una orilla el cronograma se desplaza solo: como una persona, se vuelve a apuntar
    # hasta que el puntero queda sobre la otra.
    for _ in range(10):
        box = shape(page, other)
        x = box["x"] + 3 if onto == "I" else box["x"] + box["width"] - 3
        page.mouse.move(x - 20, box["y"] + 5, steps=4)
        page.mouse.move(x, box["y"] + box["height"] / 2, steps=3)
        page.wait_for_timeout(50)

        if page.locator(TIP).get_by_text("Llévalo hasta otra tarea").count() == 0:
            return


strip = ".gantt-plan"
TIP = ".gantt-tip.is-on"


# --- El mismo cálculo que el servidor ---------------------------------------------------------


def _span(span) -> dict:
    start, end = (None if day is None else (day - EPOCH).days for day in span[:2])

    return {"start": start, "end": end, "milestone": span.milestone}


def test_what_it_shows_while_dragging_is_what_the_server_computes(plan, visitor):
    """60 proyectos al azar, con tareas fijas, en curso, terminadas y sin una de sus fechas: se
    mueve cada una de sus tareas."""
    page = visitor()
    clock = workdays()
    cases, expected = [], []

    for seed in range(60):
        chance = random.Random(seed)
        _schedule, links, nodes = invented(seed)

        for each in nodes:
            each.category = chance.choice([TaskCategory.POR_HACER] * 5 + list(TaskCategory))
            each.fixed = chance.random() < 0.15
            if not each.milestone and chance.random() < 0.15:
                if chance.random() < 0.5:
                    each.start = None
                else:
                    each.end = None

        server = Schedule(nodes, links, clock)
        moves = []

        for each in nodes:
            by = chance.randrange(-6, 12)
            old = Span(each.start, each.end, each.milestone)

            if old.end is None:
                span = old._replace(start=clock.starting(clock.moved(old.start, by)))
            elif by >= 0:
                span = slipped(old, by, clock)
            else:
                span = Span(
                    None if old.start is None else clock.moved(old.start, by),
                    clock.ending(clock.moved(old.end + ONE_DAY, by)),
                    old.milestone,
                )

            found = server.moves_after(each.id, span)
            # `stuck` mira las fechas de todas; con la suya cambiada, lo que ella espera.
            early = server.stuck(each.id, {n.id: server.span_of(n.id) for n in nodes} | {each.id: span})
            moves.append({"id": str(each.id), "span": _span(span)})
            expected.append(
                [
                    {str(task_id): _span(new) for task_id, new in found.spans.items()},
                    len(found.stuck),
                    early is not None,
                ]
            )

        cases.append(
            {
                "tasks": [
                    [str(n.id), _span(server.span_of(n.id)) | _stage(n)] for n in nodes
                ],
                "links": [
                    {"from": str(link.before), "to": str(link.after), "type": str(link.kind), "wait": link.wait}
                    for link in links
                ],
                "moves": moves,
            }
        )

    found = page.evaluate(
        """async ([url, holiday, cases]) => {
            const { calendar, schedule } = await import(url);
            const clock = calendar([0, 1, 2, 3, 4], [holiday]);

            return cases.flatMap(({ tasks, links, moves }) => {
                const engine = schedule(new Map(tasks), links, clock);

                return moves.map(({ id, span }) => {
                    const { spans, stuck } = engine.movesAfter(id, span);

                    return [Object.fromEntries(spans), stuck, engine.isEarly(id, span)];
                });
            });
        }""",
        [
            page.locator("[data-gantt-tools]").get_attribute("data-schedule-url"),
            (date(2026, 11, 11) - EPOCH).days,
            cases,
        ],
    )

    assert len(found) == 60 * 14
    assert found == expected
    # Que de verdad haya de todo.
    assert sum(bool(spans) for spans, _stuck, _early in expected) > 90
    assert sum(stuck > 0 for _spans, stuck, _early in expected) > 30
    assert sum(early for _spans, _stuck, early in expected) > 30


def _stage(node: TaskNode) -> dict:
    return {
        "fixed": node.fixed,
        "started": node.category == TaskCategory.EN_CURSO,
        "finished": node.category in (TaskCategory.HECHA, TaskCategory.CANCELADA),
    }


# --- Mover ------------------------------------------------------------------------------------


@pytest.mark.parametrize("scale", ["Días", "Semanas"])
def test_a_bar_moves_whole_workdays_and_is_saved_at_once(plan, visitor, app, scale):
    """Si no arrastra a otra, se guarda sin preguntar, y se puede deshacer."""
    page = visitor()
    option(page, scale).click()
    bases = plan.of("Comprar bases")
    start, end = dates_of(app, bases)

    drag(page, bases, 1, drop=False)
    tip = page.locator(TIP)
    expect(tip).to_contain_text("4 días laborales")
    expect(page.locator(".gantt-ghost")).to_be_attached()
    assert dates_of(app, bases) == (start, end)
    page.mouse.up()

    toast = page.locator("[data-toast]")
    expect(toast).to_contain_text("Deshacer")
    assert dates_of(app, bases) == (later(start, 1), later(end, 1))
    expect(page.locator(strip)).to_have_count(0)
    # Soltar la barra no abre la tarea.
    expect(page.locator(".task-panel")).to_be_hidden()

    toast.get_by_role("button", name="Deshacer").click()
    expect(toast).to_contain_text("Se deshizo")
    assert dates_of(app, bases) == (start, end)


def test_moving_what_others_wait_for_shows_first_what_else_moves(plan, visitor, app):
    page = visitor()
    image, first = plan.of("Preparar la imagen"), plan.of("Renovar NB-0104")
    before = dates_of(app, image), dates_of(app, first)

    drag(page, image, 7, drop=False)
    expect(page.locator(TIP)).to_contain_text("También se mueven 5 tareas")
    expect(page.locator(TIP)).to_contain_text("1 tarea no se mueve sola")
    page.mouse.up()

    # La franja dice lo mismo que la vista previa sin JavaScript, y las barras ya están allá.
    card = page.locator(strip)
    expect(card).to_contain_text("También se mueven 5 tareas")
    expect(card).to_contain_text("El proyecto termina el")
    expect(card).to_contain_text("tiene fecha fija y no se mueve")
    expect(bar(page, first)).to_have_class(re.compile("is-shifted"))
    expect(card.get_by_role("button", name="Aplicar")).to_be_focused()
    assert (dates_of(app, image), dates_of(app, first)) == before
    card.get_by_text("Ver cuáles").click()
    expect(card.locator(".shift-list > li")).to_have_count(5)

    # Cancelar lo deja como estaba.
    card.get_by_role("link", name="Cancelar").click()
    expect(card).to_have_count(0)
    expect(page.locator(".is-shifted, .is-moving, .gantt-ghost")).to_have_count(0)
    expect(row(page, image).locator("[data-open-task]")).to_be_focused()

    drag(page, image, 7)
    card.get_by_role("button", name="Aplicar").click()
    expect(card).to_have_count(0)
    expect(page.locator("[data-toast]")).to_contain_text("Deshacer")
    after = dates_of(app, image), dates_of(app, first)
    assert after[0] == tuple(later(day, 5) for day in before[0])
    assert after[1][0] > before[1][0]

    page.locator("[data-toast]").get_by_role("button", name="Deshacer").click()
    expect(page.locator("[data-toast]")).to_contain_text("Se deshizo")
    assert (dates_of(app, image), dates_of(app, first)) == before


def test_a_second_drag_continues_from_the_preview(plan, visitor, app):
    page = visitor()
    image = plan.of("Preparar la imagen")
    start, end = dates_of(app, image)

    drag(page, image, 7)
    expect(page.locator(strip)).to_be_visible()
    # La franja no tapa la barra, aunque la página sea más larga que la ventana.
    page.wait_for_function(
        """(number) => {
            const bottom = document.querySelector(`[data-bar="${number}"] .gantt-bar__box`).getBoundingClientRect().bottom;
            return bottom < document.querySelector(".gantt-plan").getBoundingClientRect().top;
        }""",
        arg=image,
    )
    drag(page, image, -7)
    # Volvió a su lugar: no hay nada que guardar.
    expect(page.locator(strip)).to_have_count(0)
    expect(page.locator(".is-moving, .is-shifted")).to_have_count(0)

    drag(page, image, 7)
    expect(page.locator(strip)).to_be_visible()
    drag(page, image, 7)
    page.locator(strip).get_by_role("button", name="Aplicar").click()
    expect(page.locator(strip)).to_have_count(0)
    assert dates_of(app, image) == (later(start, 10), later(end, 10))


def test_escape_drops_it_where_it_was(plan, visitor, app):
    page = visitor()
    image = plan.of("Preparar la imagen")
    before = shape(page, image)["x"], dates_of(app, image)

    drag(page, image, 7, drop=False)
    page.keyboard.press("Escape")
    page.mouse.up()
    settled(page)
    expect(page.locator(".is-moving, .is-shifted")).to_have_count(0)
    assert dates_of(app, image) == before[1]

    # Y con la vista previa a la vista.
    drag(page, image, 7)
    expect(page.locator(strip)).to_be_visible()
    page.keyboard.press("Escape")
    expect(page.locator(strip)).to_have_count(0)
    assert dates_of(app, image) == before[1]


def test_a_small_shake_is_still_a_click(plan, visitor, app):
    page = visitor()
    bases = plan.of("Comprar bases")
    before = dates_of(app, bases)
    x, y = take(page, bases)
    page.mouse.move(x + 2, y + 1)
    page.mouse.up()

    expect(page.locator(".task-panel")).to_be_visible()
    assert dates_of(app, bases) == before


# --- Alargar ----------------------------------------------------------------------------------


def test_each_edge_changes_one_date(plan, visitor, app):
    page = visitor()
    option(page, "Días").click()
    bases = plan.of("Comprar bases")
    start, end = dates_of(app, bases)

    drag(page, bases, -1, edge="end")
    expect(page.locator("[data-toast]")).to_contain_text("Deshacer")
    assert dates_of(app, bases) == (start, later(end, -1))

    drag(page, bases, 1, edge="start")
    expect(row(page, bases).locator(".gantt__days")).to_have_text("2")
    assert dates_of(app, bases) == (later(start, 1), later(end, -1))

    # No se da vuelta: lo menos que dura es un día.
    drag(page, bases, -9, edge="end")
    expect(row(page, bases).locator(".gantt__days")).to_have_text("1")
    assert dates_of(app, bases) == (later(start, 1), later(start, 1))


def test_stretching_a_task_with_one_date_gives_it_the_other(plan, visitor, app):
    bases = plan.of("Comprar bases")
    start, _end = dates_of(app, bases)
    change(app, bases, fecha_fin=None)
    page = visitor()
    option(page, "Días").click()

    # Moverla cambia solo la que tiene.
    drag(page, bases, 1)
    expect(page.locator("[data-toast]")).to_contain_text("Deshacer")
    assert dates_of(app, bases) == (later(start, 1), None)

    # El arrastre cuenta días de calendario: si hay un fin de semana en medio, son más de dos.
    begins, ends = later(start, 1), later(start, 3)
    drag(page, bases, (ends - begins).days, edge="end")
    expect(row(page, bases).locator(".gantt__days")).to_have_text("3")
    assert dates_of(app, bases) == (begins, ends)


# --- Lo que no se mueve -----------------------------------------------------------------------


def test_a_phase_and_a_milestone_say_what_they_can_do(plan, visitor, app):
    page = visitor()
    phase, milestone = plan.of("Instalación"), plan.of("Entrega final")

    settled(page)
    box = bar(page, phase).bounding_box()
    page.mouse.move(box["x"] + 40, box["y"] + 6)
    page.mouse.down()
    page.mouse.move(box["x"] + 70, box["y"] + 6, steps=3)
    expect(page.locator(TIP)).to_contain_text("Sus fechas son las de sus subtareas")
    page.mouse.up()
    expect(page.locator(".is-moving")).to_have_count(0)
    expect(page.locator(".task-panel")).to_be_hidden()

    # Un hito se mueve, pero no tiene orillas y le basta un círculo.
    take(page, milestone)
    expect(page.locator("[data-edge]")).to_have_count(0)
    expect(page.locator("[data-dot]")).to_have_count(1)
    page.mouse.up()


# --- Unir -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("side", "onto", "kind", "phrase"),
    [
        ("F", "I", "FI", "Empieza cuando termina"),
        ("I", "I", "II", "Empieza junto con"),
        ("F", "F", "FF", "Termina junto con"),
        ("I", "F", "IF", "Termina cuando empieza"),
    ],
)
def test_the_circles_decide_how_two_tasks_are_joined(plan, visitor, app, side, onto, kind, phrase):
    page = visitor()
    bases, last = plan.of("Comprar bases"), plan.of("Acompañar")
    before = links_of(app, last)

    join(page, bases, side, last, onto)
    expect(page.locator(TIP)).to_contain_text(phrase)
    expect(page.locator(".gantt-draft.is-joined")).to_be_attached()
    page.mouse.up()

    expect(page.locator("[data-toast]")).to_contain_text("Deshacer")
    assert links_of(app, last) == before | {bases: (kind, 0)}

    page.locator("[data-toast]").get_by_role("button", name="Deshacer").click()
    expect(page.locator("[data-toast]")).to_contain_text("Se deshizo")
    assert links_of(app, last) == before


def test_joining_two_that_overlap_previews_the_shift(plan, visitor, app):
    page = visitor()
    bases, image = plan.of("Comprar bases"), plan.of("Renovar NB-0104")
    start = dates_of(app, image)[0]
    change(app, bases, fecha_fin=later(start, 2))
    page.reload()
    expect(page.locator(".gantt__canvas")).to_be_attached()

    join(page, bases, "F", image, "I")
    page.mouse.up()
    card = page.locator(strip)
    expect(card).to_contain_text(re.compile("Se mueven? "))
    expect(page.locator(".gantt-link.is-draft")).to_be_attached()
    assert bases not in links_of(app, image)

    card.get_by_role("button", name="Aplicar").click()
    expect(card).to_have_count(0)
    assert links_of(app, image)[bases] == ("FI", 0)
    assert dates_of(app, image)[0] > start


def test_it_says_why_two_tasks_cannot_be_joined(plan, visitor, app):
    page = visitor()
    image, first = plan.of("Preparar la imagen"), plan.of("Renovar NB-0104")
    tip = page.locator(TIP)

    # Ya unidas, y al revés sería un círculo: tampoco se ofrece.
    join(page, first, "F", image, "I")
    expect(tip).to_contain_text("Ya están unidas")
    page.mouse.up()

    join(page, plan.of("Acompañar"), "F", image, "F")
    expect(tip).to_contain_text("se esperarían una a la otra")
    page.mouse.up()

    join(page, first, "F", plan.of("Compra de equipos"), "F")
    expect(tip).to_contain_text("Tiene subtareas")
    page.mouse.up()
    expect(page.locator(".gantt-draft")).to_have_count(0)
    expect(page.locator("[data-toast]")).to_have_count(0)


def test_an_arrow_opens_its_dependency_to_change_or_remove_it(plan, visitor, app):
    page = visitor()
    image, first = plan.of("Preparar la imagen"), plan.of("Renovar NB-0104")
    settled(page)
    arrow = page.locator(f'[data-arrow="{image}-{first}-FI"]')
    dialog = page.locator(".confirm-modal")

    with app.app_context():
        before = db.session.scalar(
            db.select(TareaDependencia.id)
            .join(Tarea, Tarea.id == TareaDependencia.sucesora_id)
            .where(
                Tarea.public_id == int(first),
                TareaDependencia.predecesora.has(Tarea.public_id == int(image)),
            )
        )

    assert before is not None

    page.mouse.move(*middle_of(arrow))
    expect(page.locator(TIP)).to_contain_text("Haz clic para cambiarla o quitarla")
    page.mouse.down()
    page.mouse.up()
    dialog.get_by_label("Días de espera").fill("-1")
    dialog.get_by_role("button", name="Guardar").click()
    expect(dialog).to_be_hidden()
    assert links_of(app, first)[image] == ("FI", -1)

    # Cambiarla cierra una y abre otra: hasta que la página trae la nueva, la flecha es la anterior.
    expect(page.locator(f'a[href*="/dependencies/{before}/"]')).to_have_count(0)
    settled(page)
    page.mouse.move(1, 1)
    page.mouse.click(*middle_of(arrow))
    # «Quitar» reemplaza lo que muestra el cuadro.
    dialog.get_by_role("link", name="Quitar").click()
    dialog.get_by_role("button", name=re.compile("Quitar")).click()
    expect(dialog).to_be_hidden()
    expect(arrow).to_have_count(0)
    assert image not in links_of(app, first)

    page.locator("[data-toast]").get_by_role("button", name="Deshacer").click()
    expect(arrow).to_be_attached()
    assert links_of(app, first)[image] == ("FI", -1)


# --- Con el teclado ---------------------------------------------------------------------------


def test_the_arrow_keys_move_and_stretch_and_enter_saves(plan, visitor, app):
    page = visitor()
    bases = plan.of("Comprar bases")
    start, end = dates_of(app, bases)
    link = row(page, bases).locator("[data-open-task]")

    link.focus()
    page.keyboard.press("ArrowLeft")
    page.keyboard.press("Shift+ArrowRight")
    status = page.locator('p[role="status"].visually-hidden').last
    expect(status).to_contain_text("5 días laborales")
    expect(status).to_contain_text("Enter guarda, Escape cancela")
    assert dates_of(app, bases) == (start, end)

    page.keyboard.press("Enter")
    expect(page.locator("[data-toast]")).to_contain_text("Deshacer")
    expect(page.locator(".task-panel")).to_be_hidden()
    assert dates_of(app, bases) == (later(start, -1), end)
    # Se puede seguir desde ahí.
    expect(row(page, bases).locator("[data-open-task]")).to_be_focused()

    # Escape, o pasar a otra tarea, la deja donde estaba.
    for leave in ("Escape", "Tab"):
        row(page, bases).locator("[data-open-task]").focus()
        page.keyboard.press("ArrowRight")
        expect(page.locator(".is-moving")).to_have_count(1)
        page.keyboard.press(leave)
        expect(page.locator(".is-moving")).to_have_count(0)
        assert dates_of(app, bases) == (later(start, -1), end)

    # Sin mover nada, Enter abre la tarea como siempre.
    row(page, bases).locator("[data-open-task]").focus()
    page.keyboard.press("Enter")
    expect(page.locator(".task-panel")).to_be_visible()


def test_with_the_keyboard_the_preview_can_be_applied(plan, visitor, app):
    page = visitor()
    image = plan.of("Preparar la imagen")
    start, _end = dates_of(app, image)

    row(page, image).locator("[data-open-task]").focus()
    for _ in range(5):
        page.keyboard.press("ArrowRight")
    page.keyboard.press("Enter")
    expect(page.locator(strip).get_by_role("button", name="Aplicar")).to_be_focused()
    page.keyboard.press("Enter")
    expect(page.locator(strip)).to_have_count(0)
    expect(page.locator("[data-toast]")).to_contain_text("Deshacer")
    expect(row(page, image).locator("[data-open-task]")).to_be_focused()
    assert dates_of(app, image)[0] == later(start, 5)


# --- Quién puede y qué pasa si falla ----------------------------------------------------------


def test_who_cannot_change_a_task_only_looks(plan, browser, live_server, app):
    """Un Miembro mueve las suyas, no las de otros, y no une ninguna."""
    page, seen = open_page(browser, live_server, "light")
    page.set_viewport_size({"width": 1280, "height": 1100})
    enter(page, ROLE_USERS["TECNICO"])
    visit(page, plan.url)
    expect(page.locator(".gantt__canvas")).to_be_attached()

    movable = page.locator(".gantt-bar.is-movable")
    assert 0 < movable.count() < page.locator(".gantt-bar:not(.is-group)").count()
    expect(page.locator("[data-can-link], [data-gantt-link], [data-change-link]")).to_have_count(0)

    settled(page)
    other = page.locator(".gantt-bar:not(.is-movable, .is-group)").last.get_attribute("data-bar")
    before = dates_of(app, other)
    take(page, other)
    expect(page.locator("[data-dot], [data-edge]")).to_have_count(0)
    box = shape(page, other)
    page.mouse.move(box["x"] + box["width"] / 2 + 60, box["y"] + 8, steps=4)
    expect(page.locator(TIP)).to_contain_text("No puedes cambiar sus fechas")
    page.mouse.up()
    assert dates_of(app, other) == before
    assert seen.errors == []


def test_if_someone_changed_it_meanwhile_the_bar_goes_back(plan, visitor, app):
    page = visitor()
    bases = plan.of("Comprar bases")
    before = shape(page, bases)["x"]
    with app.app_context():
        task = db.session.scalar(db.select(Tarea).where(Tarea.public_id == int(bases)))
        task.version += 1
        dates = task.fecha_inicio, task.fecha_fin
        db.session.commit()

    drag(page, bases, 1)
    expect(page.locator(".toast-region")).to_contain_text(re.compile("cambi", re.IGNORECASE))
    settled(page)
    expect(page.locator(".is-moving")).to_have_count(0)
    assert shape(page, bases)["x"] == pytest.approx(before, abs=1)
    assert dates_of(app, bases) == dates


# --- Rendimiento y accesibilidad --------------------------------------------------------------


@pytest.mark.parametrize("width", [1280, 390])
def test_moving_passes_the_checks(plan, visitor, width):
    page = visitor(width=width)
    image = plan.of("Preparar la imagen")
    results = {}

    def check(name):
        settled(page)
        results[name] = inspect(page) | {"desborde": horizontal_overflow(page)}

    row(page, image).locator("[data-open-task]").focus()
    for _ in range(3):
        page.keyboard.press("ArrowRight")
    check("con el teclado")
    # Al revisar se recorrió la página, y eso la dejó en su lugar.
    row(page, image).locator("[data-open-task]").focus()
    page.keyboard.press("ArrowRight")
    page.keyboard.press("Enter")
    expect(page.locator(strip)).to_be_visible()
    check("vista previa")
    page.locator(strip).get_by_text("Ver cuáles").click()
    check("cuáles")
    page.keyboard.press("Escape")

    assert results == {name: {"desborde": []} for name in results}


def test_with_reduced_motion_nothing_slides(plan, visitor):
    page = visitor()
    page.emulate_media(reduced_motion="reduce")
    drag(page, plan.of("Preparar la imagen"), 7)
    expect(page.locator(strip)).to_be_visible()

    assert page.evaluate("() => document.getAnimations().filter((a) => a.effect.getTiming().duration > 1).length") == 0


def test_the_kinds_of_joining_are_the_ones_the_server_accepts(plan, visitor):
    page = visitor()

    assert page.locator('[data-gantt-link] [name="tipo"] option').evaluate_all(
        "all => all.map((o) => o.value)"
    ) == [str(kind) for kind in DependencyType]
