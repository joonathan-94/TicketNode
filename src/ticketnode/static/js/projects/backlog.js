// Ordenar el backlog y llenar los sprints arrastrando (docs/11, 41.1 quinquies).
//
// Al soltar una tarea se envía el mismo formulario que «Subir» y «Bajar», que son la alternativa con
// el teclado y en el celular: antes o después de qué vecina queda y en qué sprint. La fila queda en
// su lugar nuevo mientras el servidor responde; si no se guardó, vuelve al que tenía.

const region = document.querySelector("[data-live]");

if (region) {
    let row = null;
    let origin = null;

    const sectionOf = (element) => element?.closest?.("[data-drop-sprint]") ?? null;
    const listOf = (section) => section.querySelector("[data-backlog-list]");

    // La fila ante la que caería; null es el final de la lista.
    const nextRow = (list, y) =>
        [...list.children].find((other) => {
            const box = other.getBoundingClientRect();

            return other !== row && y < box.top + box.height / 2;
        }) ?? null;

    const clear = () => {
        region.querySelectorAll(".is-drop-target, .is-drop-before, .is-drop-after").forEach((element) => {
            element.classList.remove("is-drop-target", "is-drop-before", "is-drop-after");
        });
    };

    // Una línea donde quedaría la fila.
    const mark = (section, next) => {
        clear();
        section.classList.add("is-drop-target");

        if (next) next.classList.add("is-drop-before");
        else [...listOf(section).children].filter((other) => other !== row).at(-1)?.classList.add("is-drop-after");
    };

    region.addEventListener("dragstart", (event) => {
        const found = event.target.closest?.(".backlog-row[data-move-url]");

        if (!found) return;

        // Mientras se guarda un cambio, la vista está por renovarse.
        if (region.getAttribute("aria-busy") === "true") {
            event.preventDefault();
            return;
        }

        row = found;
        event.dataTransfer.effectAllowed = "move";
        event.dataTransfer.setData("text/plain", row.querySelector("[data-open-task]").href);
        // Después de que el navegador tome la imagen que se arrastra.
        requestAnimationFrame(() => row?.classList.add("is-dragged"));
    });

    region.addEventListener("dragover", (event) => {
        const section = row && sectionOf(event.target);

        if (!section) {
            clear();
            return;
        }

        event.preventDefault();
        event.dataTransfer.dropEffect = "move";
        mark(section, nextRow(listOf(section), event.clientY));
    });

    region.addEventListener("drop", (event) => {
        const section = row && sectionOf(event.target);

        if (!section) return;

        event.preventDefault();

        const list = listOf(section);
        const next = nextRow(list, event.clientY);

        // Donde ya estaba.
        if (list === row.parentElement && next === row.nextElementSibling) return;

        origin = { row, list: row.parentElement, next: row.nextElementSibling };
        list.insertBefore(row, next);

        const form = region.querySelector("[data-move-form]");
        const previous = row.previousElementSibling;
        const data = { sprint: section.dataset.dropSprint };

        if (next) data.antes = next.dataset.task;
        else if (previous) data.despues = previous.dataset.task;

        for (const [name, value] of Object.entries(data)) {
            const field = document.createElement("input");

            Object.assign(field, { type: "hidden", name, value });
            form.append(field);
        }

        form.action = row.dataset.moveUrl;
        form.requestSubmit();
    });

    region.addEventListener("dragend", () => {
        row?.classList.remove("is-dragged");
        clear();
        row = null;
    });

    document.addEventListener("wd:live-failed", () => {
        origin?.list.insertBefore(origin.row, origin.next);
        origin = null;
        region.querySelectorAll("[data-move-form] input:not([name=csrf_token], [name=volver])").forEach((field) => field.remove());
    });

    document.addEventListener("wd:content", (event) => {
        if (event.detail.root === region) origin = null;
    });
}
