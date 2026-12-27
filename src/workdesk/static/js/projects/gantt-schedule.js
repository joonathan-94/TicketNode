// Qué más se mueve mientras se arrastra una barra del Gantt (docs/06, RN-204).
//
// Es el mismo cálculo que tasks/schedule.py y tasks/workdays.py, para responder a cada movimiento
// del puntero sin preguntar al servidor. Nada se guarda con lo que diga esto: al soltar, el servidor
// lo calcula otra vez y es lo suyo lo que se muestra y se aplica. `tests/test_browser_gantt_edit.py`
// compara los dos con proyectos al azar.
//
// No toca la página. Un día es un número entero, los que van desde el 1 de enero de 1970, y un
// **momento** es el comienzo de un día: lo que termina el viernes termina en el momento del sábado.

// El 1 de enero de 1970 fue jueves. El lunes es 0, como en el servidor.
const FIRST = 3;

export const weekday = (day) => (((day + FIRST) % 7) + 7) % 7;

export const calendar = (weekdays, holidays) => {
    const days = new Set(weekdays);
    // Los feriados que caen en un día en que se trabaja.
    const lost = holidays.filter((day) => days.has(weekday(day))).sort((a, b) => a - b);
    const closed = new Set(lost);
    const works = (day) => days.has(weekday(day)) && !closed.has(day);

    // Los días laborales de cada parte de una semana: los que hay antes del lunes, del martes...
    const partial = [0];

    for (let day = 0; day < 7; day += 1) partial.push(partial[day] + (days.has(day) ? 1 : 0));

    const lostBefore = (moment) => {
        let from = 0;
        let to = lost.length;

        while (from < to) {
            const middle = (from + to) >> 1;

            if (lost[middle] < moment) from = middle + 1;
            else to = middle;
        }

        return from;
    };

    const since = (moment) =>
        Math.floor((moment + FIRST) / 7) * days.size + partial[weekday(moment)] - lostBefore(moment);

    // Los días laborales de un momento a otro; negativo si el segundo es anterior.
    const between = (start, end) => since(end) - since(start);

    // El día en que se trabaja más cercano, hacia adelante (1) o hacia atrás (-1).
    const nearest = (day, step) => {
        let found = day;

        while (!works(found)) found += step;

        return found;
    };

    const moved = (moment, count) => {
        let left = count;
        let found = moment;

        for (; left > 0; found += 1) if (works(found)) left -= 1;

        while (left < 0) {
            found -= 1;
            if (works(found)) left += 1;
        }

        return found;
    };

    return {
        works,
        between,
        nearest,
        moved,
        // Los de una tarea, con su primer y su último día.
        length: (start, end) => between(start, end + 1),
        // El primer día de lo que empieza en ese momento y el último de lo que termina en él.
        starting: (moment) => nearest(moment, 1),
        ending: (moment) => nearest(moment - 1, -1),
    };
};

// --- Una dependencia ----------------------------------------------------------------------------

// Una tarea es `{ start, end, milestone }`, con null en la fecha que falta. Un hito solo tiene
// término. En `type`, la primera letra es el borde de la que va antes; la segunda, el de la que
// espera (FI, II, FF o IF).

const byStart = (after, type) => type[1] === "I" && !after.milestone;

const referenceOf = (before, type, toMilestone) => {
    if (type[0] === "F") return before.end === null ? null : before.end + 1;

    const day = before.milestone ? before.end : before.start;

    return day === null ? null : day + (toMilestone ? 1 : 0);
};

// Si la dependencia no se cumple, el primer día en que `after` puede empezar (o terminar).
const rightDay = (before, after, { type, wait }, clock) => {
    const starts = byStart(after, type);
    const reference = referenceOf(before, type, after.milestone);
    const planned = starts ? after.start : after.end;

    if (reference === null || planned === null) return null;
    if (clock.between(reference, starts ? planned : planned + 1) >= wait) return null;

    const earliest = clock.moved(reference, wait);

    return starts ? clock.starting(earliest) : clock.ending(earliest);
};

// La tarea en su nuevo día, con los días laborales que tenía.
const shifted = (span, type, day, clock) => {
    const starts = byStart(span, type);

    if (span.start === null || span.end === null) return { ...span, [starts ? "start" : "end"]: day };

    const length = Math.max(clock.length(span.start, span.end), 1);

    return starts
        ? { ...span, start: day, end: clock.ending(clock.moved(day, length)) }
        : { ...span, start: clock.starting(clock.moved(day + 1, -length)), end: day };
};

// --- El proyecto --------------------------------------------------------------------------------

// `tasks` es un Map de cada tarea con sus fechas y `{ finished, started, fixed }`. Cada dependencia es
// `{ from, to, type, wait }`.
export const schedule = (tasks, links, clock) => {
    const incoming = new Map();

    for (const link of links) {
        const before = tasks.get(link.from);
        const after = tasks.get(link.to);

        // Lo que ya pasó no se programa, y una tarea terminada o cancelada no detiene a nadie.
        if (!before || !after || before.finished || after.finished) continue;
        if (link.type[1] === "I" && after.started) continue;

        if (!incoming.has(link.to)) incoming.set(link.to, []);
        incoming.get(link.to).push(link);
    }

    // Cada una después de las que espera.
    const order = [];
    const seen = new Set();

    for (const first of incoming.keys()) {
        const pending = [first];

        while (pending.length) {
            const id = pending.at(-1);
            const missing = seen.has(id) ? [] : (incoming.get(id) ?? []).filter((link) => !seen.has(link.from));

            // Un círculo no puede existir; si llegara uno, que no detenga la página.
            if (missing.length && pending.length <= tasks.size) {
                pending.push(missing[0].from);
            } else {
                if (!seen.has(id)) order.push(id);
                seen.add(id);
                pending.pop();
            }
        }
    }

    const due = (link, spans) => rightDay(spans.get(link.from), spans.get(link.to), link, clock);

    // Donde cumple todo lo que espera: de las opciones, la que termina más tarde.
    const fitted = (id, spans) => {
        const last = ({ start, end }) => end ?? start;
        const first = ({ start, end }) => start ?? end;
        let best = null;

        for (const link of incoming.get(id) ?? []) {
            const day = due(link, spans);

            if (day === null) continue;

            const found = shifted(spans.get(id), link.type, day, clock);

            if (!best || last(found) > last(best) || (last(found) === last(best) && first(found) > first(best))) best = found;
        }

        return best;
    };

    return {
        // Lo que se desplaza si `id` pasa a `span`. Solo se posterga, y solo lo que espera por ella.
        movesAfter(id, span) {
            const spans = new Map(tasks);
            const moved = new Map();
            let stuck = 0;

            spans.set(id, span);

            for (const each of order) {
                const late = (incoming.get(each) ?? []).some(
                    (link) => (link.from === id || moved.has(link.from)) && due(link, spans) !== null,
                );

                if (!late || each === id) continue;

                const { fixed, started } = tasks.get(each);

                if (fixed || started) {
                    stuck += 1;
                    continue;
                }

                const { start, end, milestone } = fitted(each, spans);

                moved.set(each, { start, end, milestone });
                spans.set(each, moved.get(each));
            }

            return { spans: moved, stuck };
        },

        // Si en `span` queda antes de lo que permite alguna de las que espera.
        isEarly(id, span) {
            const spans = new Map(tasks).set(id, span);

            return (incoming.get(id) ?? []).some((link) => due(link, spans) !== null);
        },

        // Si `id` ya espera a `other`, aunque sea a través de otras.
        waitsFor(id, other) {
            const found = new Set([id]);

            // Aquí cuentan todas, también las de tareas terminadas: el servidor no admite ningún círculo.
            for (const each of found) {
                for (const link of links) if (link.to === each) found.add(link.from);
            }

            return found.has(other);
        },
    };
};
