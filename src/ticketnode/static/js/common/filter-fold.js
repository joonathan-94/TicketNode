// Los filtros de un listado, plegados en el celular: queda a la vista el buscador y el botón
// «Filtros» muestra el resto (docs/11, 41.1 octodecies). Lo que se oculta lo decide touch.css; aquí
// se abre, se cierra y se cuenta cuántos filtros hay puestos, para que ninguno quede escondido.
//
// Sin JavaScript no se pliega nada: el formulario se ve entero, como en una pantalla grande.
const FORMS = "form[data-filter-fold]";

// Cómo se muestra la lista, que no es un filtro: no esconde nada.
const LAYOUT = ["orden", "agrupar", "col"];

const isSet = (field) => {
    if (["hidden", "search"].includes(field.type) || LAYOUT.includes(field.name)) return false;
    if (field.type === "checkbox") return field.checked;
    if (field.tagName === "SELECT") return [...field.options].findIndex((option) => option.defaultSelected) > 0;

    return field.tagName === "INPUT" && field.value !== "";
};

const count = (form) => {
    const badge = form.querySelector("[data-filter-count]");
    const total = [...form.elements].filter(isSet).length;

    badge.hidden = total === 0;
    badge.textContent = total;
};

document.querySelectorAll(FORMS).forEach((form) => {
    count(form);

    // Un error en un campo escondido no se vería.
    if (form.querySelector(".is-invalid")) toggle(form, true);
});

function toggle(form, open) {
    form.classList.toggle("is-open", open);
    form.querySelector("[data-filter-toggle]").setAttribute("aria-expanded", String(open));
}

document.addEventListener("click", (event) => {
    const button = event.target.closest?.("[data-filter-toggle]");

    if (button) toggle(button.form, button.getAttribute("aria-expanded") !== "true");
});
