// Mover, alargar y unir las barras del Gantt (docs/06, RN-206; docs/11, 41.1 quater).
//
// Lo carga gantt.js, que es quien dibuja. Aquí se decide qué fechas pide cada gesto y se envía el
// mismo formulario que sin JavaScript, con live-view.js. El servidor decide:
//
// - si lo guarda, la vista se renueva con su aviso y «Deshacer»;
// - si algo más se mueve, responde con la vista previa (tasks/shifts.html): se muestra en una franja,
//   con las barras en su nuevo lugar, y se aplica o se cancela;
// - si lo rechaza, las barras vuelven a su lugar y se dice por qué.
//
// Mientras se arrastra, gantt-schedule.js calcula aquí mismo qué más se movería.
//
// Con el teclado, en el nombre de una tarea: las flechas la mueven un día laboral y con Mayúsculas
// cambian su término; Enter lo guarda y Escape lo cancela. En una pantalla táctil no se edita:
// arrastrar es recorrer el cronograma.

// Cuánto se mueve el puntero antes de que deje de ser un clic.
const SLACK = 4;
// Cerca de la orilla, el cronograma se desplaza solo.
const NEAR = 44;
const FASTEST = 16;
// Hasta dónde alcanza el inicio o el término de otra tarea al unirlas.
const REACH = 28;

export const startEditing = (chart) => {
    const { region, ROW, svg, html, shortDay } = chart;
    const fine = window.matchMedia("(any-pointer: fine)");

    // El gesto en curso, lo que se mueve con el teclado y el formulario que se envió.
    let drag = null;
    let typed = null;
    let sent = null;
    let strip = null;

    const status = html("p", "visually-hidden");

    status.setAttribute("role", "status");
    document.body.append(status);

    const form = (name) => region.querySelector(`form[data-gantt-${name}]`);
    const canMove = (task) => task?.version !== undefined && task.dated && !task.group;
    const canLink = (task) => "canLink" in chart.view().root.dataset && task?.dated && !task.group && !task.cancelled;
    // Mientras se guarda algo, la vista está por renovarse.
    const busy = () => region.getAttribute("aria-busy") === "true" || document.querySelector("dialog[open]") !== null;
    const linkOf = (id) => chart.view().tasks.get(id)?.row.querySelector("[data-open-task]");
    const plural = (count, one, many) => (count === 1 ? one : many.replace("%", count));

    // --- Las fechas de cada gesto -----------------------------------------------------------

    const saved = (task) => task.dates;
    const last = (span) => span.end ?? span.start;
    const first = (span) => span.start ?? span.end;
    const same = (a, b) => a.start === b.start && a.end === b.end;
    const iso = (day) => (day === null ? "" : chart.dateOf(day).toISOString().slice(0, 10));

    // Todo cae en un día en que se trabaja, y al moverla dura lo mismo.
    const GESTURES = {
        move(span, by, clock) {
            if (!by) return span;

            const step = Math.sign(by);

            if (span.start === null || span.end === null) {
                const day = clock.nearest(first(span) + by, step);

                return { ...span, ...(span.start === null ? { end: day } : { start: day }) };
            }

            const start = clock.nearest(span.start + by, step);
            const length = Math.max(clock.length(span.start, span.end), 1);

            return { ...span, start, end: clock.ending(clock.moved(start, length)) };
        },
        // A la que le falta una fecha, estirarla se la pone.
        end(span, by, clock) {
            if (!by) return span;

            return { ...span, start: first(span), end: Math.max(clock.nearest(last(span) + by, -1), first(span)) };
        },
        start(span, by, clock) {
            if (!by) return span;

            return { ...span, start: Math.min(clock.nearest(first(span) + by, 1), last(span)), end: last(span) };
        },
    };

    // Un día laboral más o menos: con el teclado, cada pulsación se tiene que notar.
    const stepped = (span, gesture, step, clock) => {
        const day = gesture === "end" ? last(span) : first(span);

        return GESTURES[gesture](span, clock.nearest(day + step, step) - day, clock);
    };

    const planOf = (engine, id, span) => {
        const { spans, stuck } = engine.movesAfter(id, span);

        return { id, spans: new Map([...spans, [id, span]]), others: spans.size, stuck };
    };

    const engineOf = () => {
        const { tasks, links, clock } = chart.view();
        const plain = [...tasks].map(([id, { dates, finished, started, fixed }]) => [id, { ...dates, finished, started, fixed }]);

        return chart.schedule(new Map(plain), links.filter((link) => !link.draft), clock);
    };

    const told = (task, plan, early) => {
        const span = plan.spans.get(task.id);
        const { clock } = chart.view();
        const days = span.start !== null && span.end !== null ? clock.length(span.start, span.end) : null;
        const lines = [];

        if (days !== null) lines.push([plural(days, "1 día laboral", "% días laborales")]);
        if (plan.others) lines.push([plural(plan.others, "También se mueve 1 tarea", "También se mueven % tareas"), "is-after-it"]);
        if (plan.stuck) lines.push([plural(plan.stuck, "1 tarea no se mueve sola: habrá que revisarla", "% tareas no se mueven solas: habrá que revisarlas"), "is-problem"]);
        if (early) lines.push(["Queda antes de lo que permiten sus dependencias", "is-problem"]);

        return {
            dates: first(span) === last(span) ? shortDay(last(span)) : `${shortDay(span.start)} – ${shortDay(span.end)}`,
            lines,
        };
    };

    // --- Las orillas y los círculos ---------------------------------------------------------

    const clear = () => chart.view()?.over.replaceChildren();

    const drawHandles = (id) => {
        const { boxes, tasks, over } = chart.view();
        const task = tasks.get(id);
        const box = boxes.get(id);

        clear();
        if (!fine.matches || !box || task.group) return;

        const { x1, x2, y, h } = box;
        const group = svg("g", { class: "gantt-handles", "data-handles": id });

        if (canMove(task) && !task.milestone) {
            const width = Math.min(9, (x2 - x1) / 3);

            for (const [edge, x] of [["start", x1], ["end", x2 - width]]) {
                group.append(svg("rect", { class: "gantt-edge", "data-edge": edge, x, y: y - h / 2, width, height: h }));
            }
        }

        if (canLink(task)) {
            for (const [side, x] of [["I", x1 - 10], ["F", x2 + 10]]) {
                // Un hito es un instante: basta con un círculo.
                if (side === "I" && task.milestone) continue;

                group.append(
                    svg(
                        "g",
                        { class: "gantt-dot", "data-dot": side },
                        svg("circle", { class: "gantt-dot__hit", cx: x, cy: y, r: 11 }),
                        svg("circle", { class: "gantt-dot__ring", cx: x, cy: y, r: 5 }),
                    ),
                );
            }
        }

        over.append(group);
    };

    // --- Enviar -----------------------------------------------------------------------------

    const reset = () => {
        strip?.remove();
        strip = null;
        sent = null;
        typed = null;
    };

    // Vuelve todo a su lugar.
    const cancel = (message) => {
        const id = chart.plan()?.id ?? typed?.id;
        const inside = strip?.contains(document.activeElement);

        reset();
        if (chart.view()) chart.show(null);
        if (inside) linkOf(id)?.focus();
        if (message) status.textContent = message;
    };

    // Una copia: el original queda listo para el próximo gesto (submit-feedback.js no deja enviar dos
    // veces el mismo).
    const send = (name, number, values) => {
        const original = form(name);
        const copy = original.cloneNode(true);

        copy.action = copy.action.replace("/tasks/0/", `/tasks/${number}/`);

        for (const [field, value] of Object.entries(values)) {
            if (value === null) copy.elements[field].remove();
            else copy.elements[field].value = value;
        }

        original.after(copy);
        strip?.remove();
        strip = null;
        typed = null;
        sent = copy;
        copy.requestSubmit();
    };

    const sendDates = (task, span) =>
        send("dates", task.id, {
            version: task.version,
            fecha_inicio: iso(span.start),
            fecha_fin: iso(span.end),
            fecha_fija: task.fixed ? "1" : null,
        });

    // --- La vista previa --------------------------------------------------------------------

    const readShifts = (text) =>
        text.split(" ").filter(Boolean).map((shift) => {
            const [number, start, end] = shift.split(":");

            return [number, { start: start ? chart.dayOf(start) : null, end: end ? chart.dayOf(end) : null }];
        });

    // La franja no tapa la tarea de la que habla.
    const uncover = (id) => {
        const { boxes, canvas } = chart.view();
        const box = boxes.get(id);
        const hidden = box ? canvas.getBoundingClientRect().top + box.y + ROW * 1.5 - strip.getBoundingClientRect().top : 0;

        if (hidden > 0) window.scrollBy({ top: hidden, behavior: chart.calm.matches ? "instant" : "smooth" });
    };

    // El formulario del servidor, sobre el cronograma: lo que se mueve ya se ve en las barras.
    const preview = (page, answer) => {
        const content = document.importNode(answer, true);
        const title = html("h2", "gantt-plan__title", page.querySelector(".page-title").textContent.trim());
        const list = content.querySelector(".shift-list");
        const current = chart.plan();
        const own = current.id ? [[current.id, current.spans.get(current.id)]] : [];

        chart.show({ ...current, spans: new Map([...own, ...readShifts(answer.dataset.shifts)]) });

        title.id = "gantt-plan-title";
        content.className = "gantt-plan__form";
        content.querySelector(".card-body").prepend(title);
        content.querySelector("a[data-modal-dismiss]").parentNode.className = "gantt-plan__actions";

        if (list) {
            const details = html("details", "gantt-plan__more", html("summary", "", "Ver cuáles"));

            // «Cada una conserva los días laborales que dura.»
            const note = list.nextElementSibling;

            list.replaceWith(details);
            details.append(list, note);
        }

        strip?.remove();
        strip = html("div", "gantt-plan", content);
        strip.setAttribute("role", "group");
        strip.setAttribute("aria-labelledby", title.id);
        // Al renovarse la vista, el foco vuelve al nombre de la tarea.
        if (current.id) strip.dataset.focusKey = `${current.id}-title`;
        region.append(strip);
        strip.querySelector("[type=submit], [data-modal-dismiss]").focus({ preventScroll: true });
        uncover(current.id ?? current.link.to);
        status.textContent = "";
    };

    document.addEventListener("wd:form-back", (event) => {
        const { form: returned, page } = event.detail;

        if (returned !== sent && returned.parentNode !== strip) return;

        const answer = page.querySelector("form[data-shifts]");

        // Otra cosa, como un dato que no vale: se ve en su página, como sin JavaScript.
        if (!answer || !chart.plan()) return;

        event.preventDefault();
        sent?.remove();
        sent = null;
        preview(page, answer);
    });

    document.addEventListener("wd:live-failed", (event) => {
        const { form: failed } = event.detail;

        // Si falló al aplicar la vista previa, se puede intentar de nuevo.
        if (chart.plan() && (!failed || failed === sent)) cancel();
    });

    document.addEventListener("wd:content", (event) => {
        if (event.detail.root !== region) return;

        stop?.();
        reset();
    });

    region.addEventListener("click", (event) => {
        if (!strip || !event.target.closest(".gantt-plan [data-modal-dismiss]")) return;

        event.preventDefault();
        cancel("No se cambió nada.");
    });

    // --- Con el puntero ---------------------------------------------------------------------

    // Termina el gesto sin hacer nada más. Solo existe mientras hay uno.
    let stop = null;

    // El día, con decimales, que hay bajo el puntero. No depende del desplazamiento ni de que se vuelva
    // a dibujar con más días.
    const dayAt = ({ clientX }) => {
        const { canvas, first: from, width } = chart.view();

        return from + (clientX - canvas.getBoundingClientRect().left) / width;
    };

    const moveTo = (event) => {
        const { task, base, gesture, engine } = drag;
        const by = Math.round(dayAt(event) - drag.day);
        const span = GESTURES[gesture](base, by, chart.view().clock);

        if (!drag.span || !same(drag.span, span)) {
            drag.span = span;
            drag.plan = planOf(engine, task.id, span);
            chart.move(drag.plan);
            drawHandles(task.id);
            drag.told = told(task, drag.plan, !same(span, saved(task)) && engine.isEarly(task.id, span));
        } else {
            // Las que aparecieron al desplazarse.
            chart.move(drag.plan);
        }

        chart.showTip(event, drag.told.dates, drag.told.lines);
    };

    // Por qué no se pueden unir, o null.
    const whyNot = (from, to) => {
        if (to.group) return "Tiene subtareas: une una de ellas";
        if (to.cancelled) return "Está cancelada";
        if (!to.dated) return "Todavía no tiene fechas";
        if (chart.view().links.some((link) => (link.from === from.id && link.to === to.id) || (link.from === to.id && link.to === from.id))) {
            return "Ya están unidas: haz clic en su flecha para cambiarla";
        }

        return drag.engine.waitsFor(from.id, to.id) ? "No se puede: se esperarían una a la otra" : null;
    };

    const phraseOf = (type) => {
        const text = form("link").querySelector(`option[value="${type}"]`).textContent;

        return text[0].toUpperCase() + text.slice(1);
    };

    // El inicio o el término que haya cerca del puntero, en la fila donde está.
    const targetAt = (event) => {
        const { canvas, rows, boxes } = chart.view();
        const { left, top } = canvas.getBoundingClientRect();
        const [x, y] = [event.clientX - left, event.clientY - top];
        const task = rows[Math.floor(y / ROW)];
        const box = boxes.get(task?.id);
        const found = { x, y, task: null, side: null };

        if (!box || task.id === drag.task.id || x < box.x1 - REACH || x > box.x2 + REACH) return found;

        // Un hito ocurre cuando ocurre lo que espera: no tiene dos lados.
        return { ...found, task, side: task.milestone || x < (box.x1 + box.x2) / 2 ? "I" : "F" };
    };

    const linkTo = (event) => {
        const { boxes, over, canvas } = chart.view();
        const { x, y, task, side } = targetAt(event);
        const problem = task && whyNot(drag.task, task);
        const from = boxes.get(drag.task.id);
        const to = boxes.get(task?.id);
        const type = drag.side + side;
        const joined = task !== null && problem === null;

        canvas.querySelector(".is-target")?.classList.remove("is-target");
        over.querySelector(".gantt-draft")?.remove();
        over.querySelector(".gantt-dot__goal")?.remove();
        drag.target = joined ? { task, type } : null;

        const draft = svg("g", { class: `gantt-draft${joined ? " is-joined" : ""}` });

        if (joined) {
            const route = chart.routeLinks(boxes, [{ id: "draft", from: drag.task.id, to: task.id, type }], ROW).get("draft");

            draft.append(
                svg("path", { class: "gantt-draft__line", d: route.d }),
                svg("path", { class: "gantt-draft__head", d: chart.arrowPath(route.arrow) }),
            );
            chart.view().bars.get(task.id).bar.classList.add("is-target");
            over.append(svg("circle", { class: "gantt-dot__goal", cx: side === "I" ? to.x1 - 10 : to.x2 + 10, cy: to.y, r: 6 }));
        } else {
            const out = drag.side === "F" ? 1 : -1;
            const start = (out > 0 ? from.x2 : from.x1) + out * 10;

            draft.append(svg("path", { class: "gantt-draft__line", d: `M${start} ${from.y}h${out * 10}V${y}H${x}` }));
        }

        over.prepend(draft);

        if (joined) chart.showTip(event, task.title, [[`${phraseOf(type)} «${drag.task.title}»`]]);
        else if (problem) chart.showTip(event, task.title, [[problem, "is-problem"]]);
        else chart.showTip(event, "Llévalo hasta otra tarea", [["A su inicio o a su término"]]);
    };

    // Cerca de una orilla, más rápido cuanto más cerca. Solo hacia donde se fue el puntero: una barra
    // que ya estaba en la orilla no arrastra la vista al tomarla.
    const scrollBy = (event) => {
        const { scroll, list } = chart.view();
        const box = scroll.getBoundingClientRect();
        const pull = (at, low, high, from) => {
            if (at > high - NEAR && at > from + SLACK) return Math.min((at - high + NEAR) / NEAR, 1);
            if (at < low + NEAR && at < from - SLACK) return -Math.min((low + NEAR - at) / NEAR, 1);

            return 0;
        };
        const left = box.left + list.offsetWidth;
        const across = pull(event.clientX, left, box.right, drag.from.clientX) * FASTEST;
        const down = drag.gesture === "link" ? pull(event.clientY, box.top + 52, box.bottom, drag.from.clientY) * FASTEST : 0;

        if (across || down) scroll.scrollBy({ left: across, top: down, behavior: "instant" });

        return Boolean(across || down);
    };

    // Un cuadro a la vez, y otro más mientras la vista se desplace sola.
    const follow = () => {
        drag.frame = 0;

        const scrolled = scrollBy(drag.at);

        if (drag.gesture === "link") linkTo(drag.at);
        else moveTo(drag.at);

        if (scrolled && drag) drag.frame = requestAnimationFrame(follow);
    };

    const begin = () => {
        const { task, gesture } = drag;
        const plan = chart.plan();

        drag.started = true;
        chart.hold(true);
        region.classList.toggle("is-stretching", gesture === "start" || gesture === "end");
        region.classList.toggle("is-linking", gesture === "link");
        chart.point(task.id);

        // Si ya se había movido y todavía no se aplica, se sigue desde ahí. La de otra se descarta.
        if (gesture !== "link" && plan?.id === task.id) drag.base = plan.spans.get(task.id);
        else if (plan) chart.show(null);

        strip?.remove();
        strip = null;
        typed = null;
        drag.engine = engineOf();
        drawHandles(task.id);
    };

    // Un clic que llega al soltar no abre la tarea.
    const swallowClick = () => {
        const off = new AbortController();

        window.addEventListener(
            "click",
            (event) => {
                event.preventDefault();
                event.stopPropagation();
            },
            { capture: true, signal: off.signal },
        );
        window.setTimeout(() => off.abort(), 0);
    };

    const drop = () => {
        const { task, gesture, span, plan, target, started, base } = drag;

        stop();
        if (!started) return;

        swallowClick();

        if (gesture === "link") {
            if (!target) {
                chart.point(task.id);
                return;
            }

            chart.show({ id: null, spans: new Map(), link: { from: task.id, to: target.task.id, type: target.type, wait: 0 } });
            send("link", target.task.id, { otra: `T-${task.id}`, tipo: target.type });
        } else if (!span || same(span, saved(task))) {
            cancel();
        } else {
            chart.show(plan ?? { id: task.id, spans: new Map([[task.id, base]]) });
            sendDates(task, span);
        }
    };

    const gestureOf = (target) => {
        const dot = target.closest("[data-dot]");

        if (dot) return { gesture: "link", side: dot.dataset.dot };

        const edge = target.closest("[data-edge]");

        if (edge) return { gesture: edge.dataset.edge };

        return target.closest("[data-bar]") ? { gesture: "move" } : null;
    };

    // Lo que se le dice a quien intenta mover una que no se puede.
    const tellFixed = (event, task) => {
        const why = task.group ? "Sus fechas son las de sus subtareas: mueve una de ellas" : "No puedes cambiar sus fechas";

        chart.showTip(event, task.title, [[why, "is-problem"]]);
    };

    region.addEventListener("pointerdown", (event) => {
        if (event.button !== 0 || event.pointerType === "touch" || drag || !chart.view()) return;

        const id = event.target.closest("[data-bar]")?.dataset.bar ?? event.target.closest("[data-handles]")?.dataset.handles;
        const task = chart.view().tasks.get(id);
        const found = task && gestureOf(event.target);

        if (!found) return;

        // Que no se seleccione texto ni se pierda el foco.
        event.preventDefault();
        if (busy()) return;

        const allowed = found.gesture === "link" ? canLink(task) : canMove(task);
        const done = new AbortController();
        const { signal } = done;

        drag = { ...found, task, base: saved(task), from: event, at: event, day: dayAt(event), frame: 0, started: false };

        stop = () => {
            done.abort();
            cancelAnimationFrame(drag.frame);
            drag = null;
            stop = null;
            chart.hold(false);
            region.classList.remove("is-stretching", "is-linking");
            chart.hideTip();
            clear();
        };

        window.addEventListener(
            "pointermove",
            (now) => {
                drag.at = now;

                if (!drag.started) {
                    if (Math.hypot(now.clientX - drag.from.clientX, now.clientY - drag.from.clientY) < SLACK) return;

                    if (!allowed) {
                        tellFixed(now, task);
                        drag.refused = true;
                        return;
                    }

                    begin();
                }

                drag.frame ||= requestAnimationFrame(follow);
            },
            { signal },
        );
        window.addEventListener(
            "pointerup",
            (now) => {
                if (drag.refused) {
                    swallowClick();
                    stop();
                    return;
                }

                // Lo último que se movió puede no haberse dibujado todavía.
                if (drag.started && drag.frame) {
                    cancelAnimationFrame(drag.frame);
                    drag.at = now;
                    follow();
                }

                drop();
            },
            { signal },
        );
        window.addEventListener("pointercancel", () => abandon(), { signal });
    });

    const abandon = () => {
        const { started, task } = drag;

        stop();
        if (!started) return;

        cancel();
        chart.point(task.id);
    };

    // --- Con el teclado ---------------------------------------------------------------------

    // Lo que se ve al señalarla con el puntero, junto a su barra.
    const tellTyped = (task, plan, early) => {
        const { canvas, boxes } = chart.view();
        const { left, top } = canvas.getBoundingClientRect();
        const box = boxes.get(task.id);
        const { dates, lines } = told(task, plan, early);
        const keys = "Enter guarda, Escape cancela";

        chart.showTip({ clientX: left + box.x1 - 16, clientY: top + box.y }, dates, [...lines, [keys]]);
        status.textContent = [`${task.title}: ${dates}`, ...lines.map(([text]) => text), keys].join(". ");
    };

    const type = (task, gesture, step) => {
        const { clock } = chart.view();
        const plan = chart.plan();
        const base = plan?.id === task.id ? plan.spans.get(task.id) : saved(task);
        const span = stepped(base, gesture, step, clock);

        if (plan && plan.id !== task.id) cancel();

        strip?.remove();
        strip = null;
        typed ??= { id: task.id, engine: engineOf() };
        typed.span = span;

        const next = planOf(typed.engine, task.id, span);

        chart.move(next);
        drawHandles(task.id);
        follows(task.id);
        tellTyped(task, next, !same(span, saved(task)) && typed.engine.isEarly(task.id, span));
    };

    // La barra no se sale de la vista.
    const follows = (id) => {
        const { boxes, scroll, list, rows } = chart.view();
        const box = boxes.get(id);
        const left = scroll.scrollLeft;
        const right = left + scroll.clientWidth - list.offsetWidth;

        if (box.x1 < left + 8 || (box.x2 > right - 8 && box.x1 > left + 40)) {
            chart.showDay(rows[box.row].start, "instant");
        }
    };

    region.addEventListener("keydown", (event) => {
        const row = event.target.closest?.("[data-open-task]")?.closest("[data-task]");

        if (!row || drag || event.ctrlKey || event.altKey || event.metaKey || !chart.view()) return;

        const task = chart.view().tasks.get(row.dataset.task);
        const step = { ArrowLeft: -1, ArrowRight: 1 }[event.key];

        if (step && canMove(task) && !busy() && !(event.shiftKey && task.milestone)) {
            event.preventDefault();
            type(task, event.shiftKey ? "end" : "move", step);
        } else if (event.key === "Enter" && typed?.id === task.id) {
            event.preventDefault();
            chart.hideTip();

            if (same(typed.span, saved(task))) cancel();
            else sendDates(task, typed.span);
        }
    });

    // Pasar a otra cosa sin guardar deja la barra donde estaba.
    region.addEventListener("focusout", () => {
        if (!typed) return;

        // En el cuadro siguiente: si solo se redibujó, el foco sigue en la tarea.
        requestAnimationFrame(() => {
            if (typed && linkOf(typed.id) !== document.activeElement) {
                chart.hideTip();
                cancel("No se guardó: la tarea volvió a su lugar.");
            }
        });
    });

    // Antes que los demás: Escape no debe cerrar también el panel de una tarea.
    document.addEventListener(
        "keydown",
        (event) => {
            if (event.key !== "Escape" || document.querySelector("dialog[open]")) return;
            if (!drag?.started && !typed && !strip) return;

            event.preventDefault();
            chart.hideTip();
            if (drag) abandon();
            else cancel("No se cambió nada.");
        },
        { capture: true },
    );

    return {
        // La tarea señalada cambió.
        reach: drawHandles,
        leave: () => {
            if (!drag) clear();
        },
    };
};
