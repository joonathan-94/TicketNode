// La guía de la categoría al crear un ticket (EVO-38): al elegirla, precarga la descripción.
//
// Nunca pisa lo que la persona escribió: solo entra si el campo está vacío o conserva la guía
// anterior sin tocar. Si ya había texto, la guía de la categoría queda a la vista debajo.
//
// Sin JavaScript las guías se consultan en «¿Qué conviene contar?».
const box = document.querySelector("[data-category-guides]");
const category = document.querySelector("#categoria");
const field = document.querySelector("#descripcion");

if (box && category && field) {
    const guides = new Map(
        [...box.querySelectorAll("[data-guide]")].map((guide) => [guide.dataset.guide, guide]),
    );
    const textOf = (guide) => guide.querySelector(".category-guide__text").textContent;
    const same = (a, b) => a.split(/\s+/).join(" ").trim() === b.split(/\s+/).join(" ").trim();
    const untouched = () => !field.value.trim()
        || [...guides.values()].some((guide) => same(field.value, textOf(guide)));

    const apply = () => {
        const guide = guides.get(category.value);

        if (untouched()) {
            field.value = guide ? textOf(guide) : "";
            // El contador de caracteres se entera así.
            field.dispatchEvent(new Event("input", { bubbles: true }));
        }

        const beside = Boolean(guide) && !same(field.value, textOf(guide));

        guides.forEach((each) => {
            each.hidden = each !== guide;
        });
        box.hidden = !beside;
        box.open = beside;
    };

    category.addEventListener("change", apply);
    apply();
}
