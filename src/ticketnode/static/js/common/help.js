// El botón «?» de la barra superior abre a un lado la ayuda de esa pantalla, sin salir de ella.
//
// El contenido es el tema elegido de `/help` (main/help.html): no hay una segunda versión. Se pide
// al acercar el puntero o llegar con el teclado, así que al hacer clic suele estar listo, y una sola
// vez por página. Si algo falla, el enlace abre la página de siempre.

const link = document.querySelector("[data-help-open]");

if (link) {
    let content = null;
    let panel = null;
    let waiting = false;

    const load = () => {
        content ??= fetch(link.href, { headers: { "X-TicketNode-Fetch": "1" }, credentials: "same-origin" })
            .then(async (response) => {
                const page = new DOMParser().parseFromString(await response.text(), "text/html");
                const section = page.querySelector("[data-help-content]");

                if (!response.ok || !section) throw new Error("Sin ayuda para esta pantalla");

                return section;
            })
            .catch(() => {
                // La próxima vez se intenta de nuevo.
                content = null;

                return null;
            });

        return content;
    };

    const build = (section) => {
        const element = document.createElement("dialog");
        // Los atajos solo existen en las vistas de un proyecto (projects/_shortcuts.html).
        const shortcuts = document.querySelector("[data-shortcuts-open]");

        element.className = "help-panel";
        element.setAttribute("aria-labelledby", "help-panel-title");
        element.innerHTML = `
            <button class="btn-close help-panel__close" type="button" aria-label="Cerrar la ayuda" data-help-close autofocus></button>
            <div class="help-panel__body" tabindex="0" role="region" aria-labelledby="help-panel-title"></div>
            <footer class="help-panel__footer">
                <button class="btn btn-outline-secondary btn-sm" type="button" data-help-shortcuts hidden>
                    <i class="bi bi-keyboard" aria-hidden="true"></i> Atajos de teclado
                </button>
                <a class="btn btn-outline-primary btn-sm" data-help-all>Ver toda la ayuda</a>
            </footer>
        `;
        element.querySelector(".help-panel__body").append(...section.childNodes);
        element.querySelector("[data-help-all]").href = new URL(link.href).pathname;
        // Cada consejo entra un poco después que el anterior (help.css).
        element.querySelectorAll(".help-tip, .help-state").forEach((item, index) => {
            item.style.setProperty("--order", Math.min(index, 12));
        });

        const keys = element.querySelector("[data-help-shortcuts]");

        keys.hidden = !shortcuts?.checkVisibility();
        keys.addEventListener("click", () => {
            element.close();
            shortcuts.click();
        });
        element.addEventListener("click", (event) => {
            if (event.target === element || event.target.closest("[data-help-close]")) element.close();
        });
        element.addEventListener("close", () => link.classList.remove("is-open"));
        document.body.append(element);

        return element;
    };

    link.addEventListener("pointerenter", load);
    link.addEventListener("focus", load);
    link.addEventListener("click", async (event) => {
        // En otra pestaña o ventana, como cualquier enlace.
        if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;

        event.preventDefault();

        if (waiting) return;

        waiting = true;
        const section = await load();
        waiting = false;

        if (!section) {
            window.location.assign(link.href);
            return;
        }

        panel ??= build(section);
        link.classList.add("is-open");
        panel.showModal();
        panel.querySelector(".help-panel__body").scrollTop = 0;
    });
}
