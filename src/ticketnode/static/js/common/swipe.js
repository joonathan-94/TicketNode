// Cerrar con el dedo lo que se abre encima de la página en el celular (docs/11, 41.1 octodecies):
// el menú lateral se arrastra hacia la izquierda y las ventanas, desde su encabezado, hacia abajo.
// Es un atajo: la cruz, el velo y la tecla Escape siguen igual.
//
// Lo que se arrastra sigue al dedo (`translate`); al soltarlo, se cierra si pasó de un tercio de su
// tamaño o si el gesto fue rápido, y si no, vuelve a su lugar. Con «reducir movimiento» no se
// mueve, pero el gesto cierra igual.
const START = 10;
const FAST = 0.5;
const calm = window.matchMedia("(prefers-reduced-motion: reduce)");
const phone = window.matchMedia("(max-width: 575.98px)");

const KINDS = [
    {
        handle: ".sidebar-panel.show",
        panel: ".sidebar-panel",
        axis: "x",
        sign: -1,
        close: (panel) => window.bootstrap?.Offcanvas.getInstance(panel)?.hide(),
    },
    {
        handle: "dialog[open] .confirm-modal__header",
        panel: "dialog",
        axis: "y",
        sign: 1,
        only: () => phone.matches,
        // El mismo camino que la cruz: quien la escucha decide si se puede cerrar.
        close: (panel) => panel.querySelector(".btn-close")?.click(),
    },
];

let drag = null;

const finish = () => {
    document.removeEventListener("touchmove", follow);
    drag?.panel.classList.remove("is-dragged");
    drag?.panel.style.removeProperty("translate");
    drag = null;
};

document.addEventListener("touchstart", (event) => {
    finish();

    if (event.touches.length !== 1) return;

    const kind = KINDS.find(({ handle, only }) => event.target.closest?.(handle) && (!only || only()));

    if (!kind) return;

    const { clientX: x, clientY: y } = event.touches[0];

    drag = { ...kind, panel: event.target.closest(kind.panel), x, y, time: event.timeStamp, moved: 0, on: false };
    // Solo mientras dura el gesto: así el desplazamiento de la página nunca espera a este script.
    document.addEventListener("touchmove", follow, { passive: false });
}, { passive: true });

function follow(event) {
    if (!drag) return;

    const dx = event.touches[0].clientX - drag.x;
    const dy = event.touches[0].clientY - drag.y;
    const [along, across] = drag.axis === "x" ? [dx, dy] : [dy, dx];

    if (!drag.on) {
        if (Math.abs(across) > START && Math.abs(across) > Math.abs(along)) {
            // Era un desplazamiento, no un cierre.
            finish();
            return;
        }

        if (along * drag.sign < START) return;

        drag.on = true;
        drag.panel.classList.add("is-dragged");
    }

    // Lo que se está cerrando no desplaza la página de abajo.
    if (event.cancelable) event.preventDefault();

    drag.moved = Math.max(0, along * drag.sign);

    if (!calm.matches) {
        const offset = `${drag.moved * drag.sign}px`;

        drag.panel.style.translate = drag.axis === "x" ? offset : `0 ${offset}`;
    }
}

document.addEventListener("touchend", (event) => {
    if (!drag) return;

    const { panel, axis, moved, time, on, close } = drag;
    const size = axis === "x" ? panel.offsetWidth : panel.offsetHeight;
    const closes = on && (moved > size / 3 || moved / (event.timeStamp - time) > FAST);

    finish();

    if (closes) close(panel);
});

document.addEventListener("touchcancel", finish);
