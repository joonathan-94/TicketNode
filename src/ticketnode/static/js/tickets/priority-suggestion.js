// La prioridad sugerida al crear un ticket (EVO-13): según el impacto y la urgencia elegidos.
//
// Solo sugiere: la prioridad cambia únicamente si la persona pulsa el botón.
const box = document.querySelector("[data-priority-matrix]");
const impact = document.querySelector("#impacto");
const urgency = document.querySelector("#urgencia");
const priority = document.querySelector("#prioridad");

if (box && impact && urgency && priority) {
    const matrix = JSON.parse(box.dataset.priorityMatrix);
    const name = box.querySelector("[data-priority-name]");
    const button = box.querySelector("[data-priority-apply]");
    const suggested = () => matrix[`${impact.value}-${urgency.value}`];

    const show = () => {
        const found = suggested();
        box.hidden = !found;

        if (found) {
            name.textContent = found.name;
            button.hidden = priority.value === String(found.id);
        }
    };

    button.addEventListener("click", () => {
        priority.value = String(suggested().id);
        show();
        priority.focus();
    });
    [impact, urgency, priority].forEach((field) => field.addEventListener("change", show));
    show();
}
