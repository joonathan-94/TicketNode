// Mejora progresiva: los botones que ponen los signos del formato de un documento (`rich_text.py`)
// por la persona. Sin JavaScript no se muestran y los signos se escriben a mano.
//
// Se escribe con `insertText` para que Ctrl + Z también lo deshaga; `setRangeText` es la salida de
// un navegador que no lo admita.

const MARKS = {
    title: { pattern: /^#+\s+/, mark: () => "## " },
    list: { pattern: /^[-*]\s+/, mark: () => "- " },
    steps: { pattern: /^\d{1,3}[.)]\s+/, mark: (position) => `${position + 1}. ` },
};
const ANY_MARK = /^(#+|[-*]|\d{1,3}[.)])\s+/;

const replace = (field, start, end, text) => {
    field.focus();
    field.setSelectionRange(start, end);

    if (!document.execCommand("insertText", false, text)) {
        field.setRangeText(text, start, end, "end");
        field.dispatchEvent(new Event("input", { bubbles: true }));
    }
};

// Pone el signo en cada línea elegida; si todas lo tenían, lo quita.
const formatLines = (field, { pattern, mark }) => {
    const { value, selectionStart, selectionEnd } = field;
    const start = value.lastIndexOf("\n", selectionStart - 1) + 1;
    const next = value.indexOf("\n", selectionEnd);
    const end = next === -1 ? value.length : next;
    const lines = value.slice(start, end).split("\n");
    const marked = lines.every((line) => !line.trim() || pattern.test(line)) && lines.some((line) => line.trim());
    let position = 0;
    const text = lines
        .map((line) => {
            if (!line.trim() && lines.length > 1) {
                return line;
            }

            const plain = line.trimStart().replace(ANY_MARK, "");

            return marked ? plain : mark(position++) + plain;
        })
        .join("\n");

    replace(field, start, end, text);
};

const formatBold = (field) => {
    const { value, selectionStart, selectionEnd } = field;
    const chosen = value.slice(selectionStart, selectionEnd);
    const text = chosen.trim();

    if (!text) {
        // Sin nada elegido, el cursor queda entre los signos.
        replace(field, selectionStart, selectionEnd, "****");
        field.setSelectionRange(selectionStart + 2, selectionStart + 2);
        return;
    }

    const from = selectionStart + chosen.indexOf(text);
    const bold = /^\*\*[^\n]+\*\*$/.test(text);

    // Cada línea por separado: la negrita no pasa de una a otra.
    replace(
        field,
        from,
        from + text.length,
        bold ? text.slice(2, -2) : text.split("\n").map((line) => (line.trim() ? `**${line.trim()}**` : line)).join("\n"),
    );
};

document.querySelectorAll("[data-format-for]").forEach((bar) => {
    const field = document.getElementById(bar.dataset.formatFor);

    // Entre la etiqueta y el campo.
    field.before(bar);
    bar.hidden = false;

    bar.addEventListener("click", (event) => {
        const kind = event.target.closest("[data-format]")?.dataset.format;

        if (kind === "bold") {
            formatBold(field);
        } else if (kind) {
            formatLines(field, MARKS[kind]);
        }
    });
});
