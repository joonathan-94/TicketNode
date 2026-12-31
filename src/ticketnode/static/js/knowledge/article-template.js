// Al elegir «Guía» o «Runbook» en el editor, precarga su plantilla (EVO-03).
//
// Nunca pisa lo escrito: solo entra si el campo está vacío o conserva otra plantilla sin tocar.
// Sin JavaScript las plantillas se copian desde «Plantillas de guía y de runbook».
const kind = document.querySelector("#tipo");
const field = document.querySelector("#contenido");
const templates = new Map(
    [...document.querySelectorAll("[data-template]")].map(
        (each) => [each.dataset.template, each.textContent],
    ),
);

if (kind && field) {
    const same = (a, b) => a.replace(/\s+/g, " ").trim() === b.replace(/\s+/g, " ").trim();

    kind.addEventListener("change", () => {
        const untouched = !field.value.trim()
            || [...templates.values()].some((text) => same(field.value, text));

        if (untouched) {
            field.value = templates.get(kind.value) ?? "";
            // El contador de caracteres se entera así.
            field.dispatchEvent(new Event("input", { bubbles: true }));
        }
    });
}
