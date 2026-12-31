// La Lista y el Tablero cambian sin recargar la página (docs/11, 41.1 ter).
//
// No hay una segunda versión de nada: se envía el mismo formulario que sin JavaScript, el
// servidor decide y, cuando responde que se vuelve a esta vista, se pide la página otra vez y se
// reemplaza lo que hay dentro de `data-live`. Así el orden, los avances, los límites y los
// permisos son siempre los del servidor. Los avisos de esa página («T-12 pasó a «Hecha».
// Deshacer») se muestran abajo.
//
// Avisa con tres eventos: `wd:content` con cada trozo nuevo de página, `wd:live-failed` cuando
// algo no se guardó y `wd:form-back` cuando el servidor respondió con otra página, por ejemplo una
// vista previa (projects/gantt-edit.js la muestra y lo cancela). Si el servidor manda a otro sitio
// (la sesión terminó), se va allí.
//
// Mejora progresiva: sin JavaScript, cada formulario recarga la página.

const region = document.querySelector("[data-live]");

if (region) {
    const FETCH = { "X-TicketNode-Fetch": "1" };
    // Los formularios que se envían desde aquí: los de la vista, el panel y «Deshacer».
    const PLACES = "[data-live], [data-live-panel], .toast-region";
    const toasts = document.querySelector(".toast-region");

    // Una cosa a la vez: dos respuestas cruzadas dejarían a la vista lo más viejo.
    let queue = Promise.resolve();

    const enqueue = (task) => {
        queue = queue.then(task).catch(() => fail(null, "No se pudo actualizar la vista. Recarga la página."));

        return queue;
    };

    const sameView = (href) => new URL(href, window.location.href).pathname === window.location.pathname;

    // La dirección a la que manda el servidor, si respondió con ella y es de TicketNode (igual
    // que en confirm-modal.js: un script no importa a otro).
    const redirectTarget = async (response) => {
        if (!response.ok || !response.headers.get("Content-Type")?.includes("application/json")) {
            return null;
        }

        const target = new URL((await response.json()).redirect, window.location.href);

        return target.origin === window.location.origin ? target.href : null;
    };

    const tell = (root) => document.dispatchEvent(new CustomEvent("wd:content", { detail: { root } }));

    const showMessages = (messages) => {
        toasts.replaceChildren(
            ...messages.map((message) => {
                const toast = document.importNode(message, true);

                toast.classList.add("wd-toast");

                return toast;
            }),
        );
        tell(toasts);
    };

    const fail = (form, text) => {
        const message = document.createElement("div");

        message.className = "alert alert-danger alert-dismissible";
        message.setAttribute("role", "alert");
        message.innerHTML = `<span class="wd-toast__text"></span>
            <button class="btn-close" type="button" data-bs-dismiss="alert" aria-label="Cerrar aviso"></button>`;
        message.firstElementChild.textContent = text;
        showMessages([message]);
        region.removeAttribute("aria-busy");
        document.dispatchEvent(new CustomEvent("wd:live-failed", { detail: { form } }));
    };

    const scrollers = () => [region, ...region.querySelectorAll("[data-keep-scroll]")];

    // Lo que cambió de lugar se desliza desde donde estaba: se ve qué se movió y adónde. El Gantt
    // anima sus barras por su cuenta (projects/gantt.js).
    const MOVABLE = ".board-card[data-task], .backlog-row[data-task]";
    const calm = window.matchMedia("(prefers-reduced-motion: reduce)");

    // Cada tarea con su lugar en la ventana. Una que sale en dos carriles no se sabe de cuál viene.
    const places = () => {
        const found = new Map();

        region.querySelectorAll(MOVABLE).forEach((element) => {
            const id = element.dataset.task;

            found.set(id, found.has(id) ? null : { element, box: element.getBoundingClientRect() });
        });

        return found;
    };

    const slide = (before) => {
        if (calm.matches || !before.size) return;

        const style = getComputedStyle(document.documentElement);
        const timing = {
            duration: Number.parseFloat(style.getPropertyValue("--wd-duration-enter")),
            easing: style.getPropertyValue("--wd-ease-out"),
        };
        const inView = ({ top, bottom }) => bottom > 0 && top < window.innerHeight;

        places().forEach((now, id) => {
            const old = before.get(id);

            if (!now || !old || !(inView(now.box) || inView(old.box))) return;

            const [x, y] = [old.box.left - now.box.left, old.box.top - now.box.top];

            if (Math.abs(x) >= 1 || Math.abs(y) >= 1) {
                now.element.animate([{ translate: `${x}px ${y}px` }, { translate: "0 0" }], timing);
            }
        });
    };

    // Pide esta misma página y pone lo nuevo, sin mover el foco ni el desplazamiento.
    const refresh = async () => {
        region.setAttribute("aria-busy", "true");

        const response = await fetch(window.location.href, {
            headers: FETCH,
            credentials: "same-origin",
            cache: "no-store",
        });
        const target = await redirectTarget(response.clone());

        if (target) {
            window.location.assign(target);
            return;
        }

        const page = new DOMParser().parseFromString(await response.text(), "text/html");
        const fresh = page.querySelector("[data-live]");

        if (!response.ok || !fresh) {
            window.location.reload();
            return;
        }

        const focused = region.contains(document.activeElement);
        // Dónde sigue el foco: en lo mismo o, si ya no está, en lo que indica `data-focus-or`.
        const { focusKey, focusOr } = document.activeElement?.closest("[data-focus-key]")?.dataset ?? {};
        const positions = scrollers().map((element) => [element.dataset.keepScroll, element.scrollLeft]);

        const before = places();

        region.replaceChildren(...document.importNode(fresh, true).childNodes);

        scrollers().forEach((element, index) => {
            const [name, left] = positions[index] ?? [];

            if (name === element.dataset.keepScroll) element.scrollLeft = left;
        });

        region.removeAttribute("aria-busy");
        showMessages([...page.querySelectorAll("[data-flash], [data-toast]")]);
        tell(region);

        if (focused) {
            const again = [focusKey, focusOr]
                .filter(Boolean)
                .map((key) => region.querySelector(`[data-focus-key="${CSS.escape(key)}"]`))
                .find(Boolean);

            (again || region).focus({ preventScroll: true });
        }

        slide(before);
    };

    const send = async (form, submitter) => {
        let response;

        region.setAttribute("aria-busy", "true");

        try {
            // Un botón puede enviar el formulario a otra dirección (`formaction`).
            const action = submitter?.hasAttribute("formaction") ? submitter.formAction : form.action;

            response = await fetch(action, {
                method: "POST",
                body: new FormData(form, submitter ?? null),
                headers: FETCH,
                credentials: "same-origin",
            });
        } catch {
            fail(form, "No hay conexión con TicketNode: el cambio no se guardó.");
            return;
        }

        if (!response.ok) {
            fail(form, "El cambio no se guardó. Recarga la página para ver cómo está ahora.");
            return;
        }

        const target = await redirectTarget(response.clone());

        if (target && sameView(target)) {
            await refresh();
        } else if (target) {
            window.location.assign(target);
        } else {
            const page = new DOMParser().parseFromString(await response.text(), "text/html");
            const back = new CustomEvent("wd:form-back", { cancelable: true, detail: { form, page } });

            // Volvió una página: un error o algo que falta confirmar. No se guardó nada, así que, si
            // nadie sabe mostrarlo, se repite de la forma normal, que lo muestra.
            if (document.dispatchEvent(back)) HTMLFormElement.prototype.submit.call(form);
            else region.removeAttribute("aria-busy");
        }
    };

    // Para poder enfocarla cuando lo que tenía el foco ya no está.
    region.tabIndex = -1;

    // En `window`, después de submit-feedback.js: un segundo envío del mismo formulario ya llega
    // cancelado.
    window.addEventListener("submit", (event) => {
        const form = event.target;

        if (event.defaultPrevented || form.method !== "post" || !form.closest(PLACES)) return;

        event.preventDefault();
        enqueue(() => send(form, event.submitter));
    });

    // Una confirmación o un dato que se guardó en el modal y vuelve a esta vista. Lo que se abrió
    // desde fuera (el menú de vistas guardadas) cambia algo que aquí no se renueva: se navega.
    document.addEventListener("wd:navigate", (event) => {
        if (!sameView(event.detail.href) || !event.detail.opener?.closest(PLACES)) return;

        event.preventDefault();
        enqueue(refresh);
    });
}
