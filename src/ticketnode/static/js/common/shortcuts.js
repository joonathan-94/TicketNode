// Los atajos de teclado de los tickets y del resto de la aplicación (docs/06, RN-276). La ayuda que
// abre «?» está en layouts/shortcuts.html.
//
// Como los de los proyectos (projects/shortcuts.js): se comparan con el carácter escrito y no hacen
// nada mientras se escribe, con un cuadro abierto ni junto a Ctrl, Alt o Cmd. Las vistas de un
// proyecto tienen los suyos y aquí no se hace nada.

const help = document.querySelector("[data-app-shortcuts]");

if (help && !document.querySelector("[data-shortcuts]")) {
    const TYPING = "textarea, select, input:not([type=checkbox], [type=radio])";

    const links = () => [...document.querySelectorAll("a[data-row-link]")].filter((link) => link.checkVisibility());

    const move = (step) => {
        const all = links();
        const now = all.indexOf(document.activeElement);
        const next = all[now === -1 ? 0 : Math.min(Math.max(now + step, 0), all.length - 1)];

        next?.focus();
        next?.scrollIntoView({ block: "nearest" });
    };

    const search = () => {
        const wide = document.querySelector("#topbar-search");

        if (wide.checkVisibility()) {
            wide.select();
            return;
        }

        document.querySelector(".topbar-search").open = true;
        document.querySelector("#mobile-search").select();
    };

    const ACTIONS = {
        "/": search,
        n: () => window.location.assign(help.dataset.new),
        j: () => move(1),
        k: () => move(-1),
        "?": () => help.showModal(),
    };

    document.addEventListener("keydown", (event) => {
        const action = ACTIONS[event.key?.toLowerCase()];

        if (!action || event.defaultPrevented || event.ctrlKey || event.altKey || event.metaKey) return;
        if (event.target.closest?.(TYPING) || event.target.isContentEditable) return;
        if (document.querySelector("dialog[open]")) return;

        event.preventDefault();
        action();
    });

    help.addEventListener("click", (event) => {
        if (event.target === help || event.target.closest("[data-shortcuts-close]")) help.close();
    });
}
