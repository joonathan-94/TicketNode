// Mejora progresiva: en el formulario de una tarea que se repite muestra solo lo que pide la
// frecuencia elegida. Sin JavaScript se ve todo y cada dato dice cuándo hace falta.

const form = document.querySelector("[data-recurring-form]");
const frequency = form?.querySelector("[name='frecuencia']");

const update = () => {
    form.querySelectorAll("[data-shown-for]").forEach((part) => {
        part.hidden = !part.dataset.shownFor.split(" ").includes(frequency.value);
    });
};

if (frequency) {
    frequency.addEventListener("change", update);
    update();
}
