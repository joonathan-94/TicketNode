// Las respuestas predefinidas del compositor (EVO-36): elegir una copia su texto en el editor,
// sin enviarlo. Lo ya escrito se conserva: el texto entra donde está el cursor.
//
// Sin JavaScript cada respuesta es un enlace que vuelve a la página con su texto en el editor.
const plain = (text) => text.normalize("NFD").replace(/\p{Diacritic}/gu, "").toLowerCase();

const filter = (menu, query) => {
    let shown = 0;

    menu.querySelectorAll(".replies__item").forEach((item) => {
        const match = plain(item.querySelector(".replies__title").textContent).includes(plain(query));

        item.parentElement.hidden = !match;
        shown += match;
    });
    menu.querySelector("[data-replies-empty]").hidden = shown > 0;
};

const insert = (field, text) => {
    const { value, selectionStart: start, selectionEnd: end } = field;
    // En un párrafo aparte de lo que hubiera antes.
    const before = value.slice(0, start).replace(/\n*$/, "");
    const after = value.slice(end);
    const added = `${before ? "\n\n" : ""}${text}`;

    field.value = before + added + (after && !after.startsWith("\n") ? "\n\n" : "") + after;
    field.focus();
    field.setSelectionRange(before.length + added.length, before.length + added.length);
    // El contador de caracteres y el aviso de «sin guardar» se enteran así.
    field.dispatchEvent(new Event("input", { bubbles: true }));
};

document.querySelectorAll("[data-replies]").forEach((menu) => {
    const search = menu.querySelector("[data-replies-search]");

    search.hidden = false;
    search.addEventListener("input", () => filter(menu, search.value));
    // Enter en el buscador elige la primera; no publica el comentario.
    search.addEventListener("keydown", (event) => {
        if (event.key !== "Enter") return;

        event.preventDefault();
        menu.querySelector("li:not([hidden]) > .replies__item")?.click();
    });

    menu.addEventListener("click", (event) => {
        const item = event.target.closest("[data-reply]");

        if (!item) return;

        event.preventDefault();
        menu.open = false;
        search.value = "";
        filter(menu, "");
        insert(menu.closest("form").elements.contenido, item.dataset.reply);
    });
});
