// El calendario (docs/11, 41.1 quater).
//
// - Marcar una capa la aplica, sin pulsar nada más. El formulario es el mismo que sin JavaScript, y
//   live-view.js lo envía y renueva la vista.
// - Una tarea de varias semanas se dibuja en varios trozos: al señalar uno se ven todos.

const region = document.querySelector("[data-live]");

if (region) {
    // Lo que tarda alguien en marcar dos casillas seguidas.
    const WAIT = 350;
    const layers = () => region.querySelector("[data-cal-layers]");

    let timer = null;
    // Las casillas cambiadas mientras se guardaba lo anterior: al renovarse la vista volverían atrás.
    const late = new Map();

    const submitSoon = () => {
        clearTimeout(timer);
        timer = setTimeout(() => layers()?.requestSubmit(), WAIT);
    };

    region.addEventListener("change", (event) => {
        if (!event.target.closest("[data-cal-layers]")) return;

        if (layers().dataset.submitting) late.set(event.target.id, event.target.checked);
        else submitSoon();
    });

    document.addEventListener("wd:content", (event) => {
        if (event.detail.root !== region || late.size === 0) return;

        late.forEach((checked, id) => {
            const box = document.getElementById(id);

            if (box) box.checked = checked;
        });
        late.clear();
        submitSoon();
    });

    const point = (event) => {
        const task = event.target.closest?.(".cal-bar")?.dataset.task;

        region.querySelectorAll(".cal-bar.is-pointed").forEach((bar) => {
            if (bar.dataset.task !== task) bar.classList.remove("is-pointed");
        });

        if (task) {
            region.querySelectorAll(`.cal-bar[data-task="${task}"]`).forEach((bar) => bar.classList.add("is-pointed"));
        }
    };

    region.addEventListener("pointerover", point);
    region.addEventListener("focusin", point);
    region.addEventListener("pointerleave", point);
}
