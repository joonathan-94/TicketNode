// Buscar en la ayuda (main/help.html): deja a la vista los temas que tienen todas las palabras y los
// abre. Sin tildes ni mayúsculas. Al borrar lo escrito, cada tema vuelve a como estaba. Sin
// JavaScript el campo no aparece y los temas se abren uno a uno.

const box = document.querySelector("[data-help-search]");

if (box) {
    const field = box.querySelector("input");
    const count = box.querySelector("[data-help-count]");
    const empty = document.querySelector("[data-help-empty]");
    const plain = (text) => text.normalize("NFD").replace(/\p{Diacritic}/gu, "").toLowerCase();
    const topics = [...document.querySelectorAll("[data-help-topics] > details")].map((element) => ({
        element,
        text: plain(element.textContent),
    }));
    let before = null;

    const search = () => {
        const words = plain(field.value).split(/\s+/).filter(Boolean);

        if (words.length) before ??= topics.map(({ element }) => element.open);

        const found = topics.filter(({ element, text }, index) => {
            const matches = words.every((word) => text.includes(word));

            element.hidden = !matches;
            if (words.length) element.open = matches;
            else if (before) element.open = before[index];

            return matches;
        });

        if (!words.length) before = null;
        empty.hidden = found.length > 0;
        count.textContent = words.length ? `${found.length} ${found.length === 1 ? "tema" : "temas"}` : "";
    };

    field.addEventListener("input", search);
    box.hidden = false;
    // Al volver atrás, el navegador puede conservar lo escrito.
    search();
}
