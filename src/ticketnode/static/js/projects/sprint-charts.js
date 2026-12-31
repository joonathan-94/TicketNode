// La lectura de los gráficos de los sprints y del flujo: al pasar el mouse o tocar, y con las flechas del teclado,
// muestra los valores del punto más cercano (docs/11, 41.1 sexies y octies).
//
// Mejora progresiva: el dibujo lo hace el servidor y los mismos valores están en la tabla de cada
// gráfico. Los puntos vienen en `data-points`.
const SVG = "http://www.w3.org/2000/svg";

const svg = (name, className) => {
    const node = document.createElementNS(SVG, name);

    node.setAttribute("class", className);

    return node;
};

const valueLine = ({ key, name, value }, bars) => {
    const line = document.createElement("span");
    const mark = document.createElement("span");
    const amount = document.createElement("strong");

    mark.className = `sprint-chart__key sprint-chart__key--${bars ? "bar-" : ""}${key}`;
    amount.textContent = value;
    line.append(mark, amount, ` ${name}`);

    return line;
};

const setUp = (area) => {
    const plot = area.querySelector(".sprint-chart__plot");
    const canvas = area.querySelector(".sprint-chart__canvas");
    const columns = [...area.querySelectorAll("[data-place]")];
    const points = JSON.parse(area.dataset.points);
    const height = canvas.querySelector("svg").getAttribute("height");
    const tip = document.createElement("div");
    const reading = svg("g", "sprint-chart__reading");
    let current = null;

    tip.className = "sprint-chart__tip";
    tip.setAttribute("role", "status");
    canvas.append(reading);
    plot.append(tip);

    const hide = () => {
        current = null;
        area.classList.remove("is-read");
        reading.replaceChildren();
        tip.replaceChildren();
    };

    const show = (index) => {
        if (index === current) return;

        const { x, title, rows } = points[index];
        const heading = document.createElement("strong");

        current = index;
        heading.textContent = title;
        tip.replaceChildren(heading, ...rows.map((row) => valueLine(row, columns.length > 0)));

        if (columns.length) {
            area.classList.add("is-read");
            columns.forEach((node) => node.classList.toggle("is-on", Number(node.dataset.place) === index));
        } else {
            const guide = svg("line", "sprint-chart__guide");

            for (const [name, value] of [["x1", `${x}%`], ["x2", `${x}%`], ["y1", 0], ["y2", height]]) {
                guide.setAttribute(name, value);
            }

            reading.replaceChildren(
                guide,
                ...rows.map((row) => {
                    const dot = svg("circle", `sprint-chart__dot sprint-chart__dot--${row.key}`);

                    dot.setAttribute("cx", `${x}%`);
                    dot.setAttribute("cy", row.y);
                    dot.setAttribute("r", 5);

                    return dot;
                }),
            );
        }

        // Al lado del punto, hacia donde haya lugar.
        const place = (plot.clientWidth * x) / 100;
        const gap = columns.length ? 30 : 12;
        const left = place + gap + tip.offsetWidth > plot.clientWidth ? place - gap - tip.offsetWidth : place + gap;

        tip.style.left = `${Math.max(0, left)}px`;
    };

    const nearest = (event) => {
        const box = plot.getBoundingClientRect();
        const at = (100 * (event.clientX - box.left)) / box.width;
        const distances = points.map((point) => Math.abs(point.x - at));

        return distances.indexOf(Math.min(...distances));
    };

    plot.addEventListener("pointermove", (event) => show(nearest(event)));
    plot.addEventListener("pointerdown", (event) => show(nearest(event)));
    plot.addEventListener("pointerleave", (event) => {
        // Con el dedo, la lectura se queda hasta tocar otra parte.
        if (event.pointerType === "mouse") hide();
    });

    // Con el teclado: Tab llega al gráfico y las flechas lo recorren.
    plot.tabIndex = 0;
    plot.setAttribute("role", "group");
    plot.setAttribute("aria-label", "Gráfico: recórrelo con las flechas izquierda y derecha");
    plot.addEventListener("focus", () => {
        if (current === null && plot.matches(":focus-visible")) show(points.length - 1);
    });
    plot.addEventListener("blur", hide);
    plot.addEventListener("keydown", (event) => {
        const last = points.length - 1;
        const from = current ?? last;
        const to = {
            ArrowLeft: Math.max(0, from - 1),
            ArrowRight: Math.min(last, from + 1),
            Home: 0,
            End: last,
        }[event.key];

        if (event.key === "Escape") hide();

        if (to === undefined) return;

        event.preventDefault();
        show(to);
    });
};

document.querySelectorAll("[data-sprint-chart]").forEach(setUp);
