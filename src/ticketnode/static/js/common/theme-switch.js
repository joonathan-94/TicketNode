// El selector de tema, tamaño del texto y contraste: el del menú del usuario y la tarjeta
// «Apariencia» de «Mi cuenta» (los dos son un formulario `data-theme-form` que envía a
// /account/theme; el menú, solo la elección del botón que se pulsó).
//
// Sin JavaScript, el formulario se envía como siempre y el servidor vuelve a «Mi cuenta» con
// el tema ya puesto. Con él, la página cambia al instante, sin recargar: se aplica
// (`window.ticketnodeTheme`, de theme-state.js) y se guarda en la cuenta en segundo plano. Si el
// servidor no responde con un 204 (la sesión terminó, la cuenta debe cambiar su contraseña...),
// se navega adonde mande o se repite el envío normal, que muestra lo que pasó.
const FETCH = { "X-TicketNode-Fetch": "1" };
const CHOICES = {
    preferencia_tema: { SISTEMA: "system", CLARO: "light", OSCURO: "dark" },
    tamano_texto: { NORMAL: "normal", GRANDE: "large", MUY_GRANDE: "xlarge" },
    contraste: { NORMAL: "normal", ALTO: "high" },
};
const forms = [...document.querySelectorAll("form[data-theme-form]")];

// Todos los selectores de la página muestran la misma elección.
const show = (name, value) => {
    for (const form of forms) {
        form.querySelectorAll(`button[name="${name}"]`).forEach((button) => {
            button.setAttribute("aria-pressed", String(button.value === value));
        });
        form.querySelectorAll(`input[name="${name}"]`).forEach((input) => {
            input.checked = input.value === value;
        });
    }
};

const apply = (name, value, origin) => {
    const choice = CHOICES[name][value];

    if (name === "preferencia_tema") window.ticketnodeTheme.choose(choice, origin);
    if (name === "tamano_texto") window.ticketnodeTheme.read("text", choice);
    if (name === "contraste") window.ticketnodeTheme.read("contrast", choice);
};

// El centro del botón que se pulsó: desde ahí se abre el tema nuevo.
const centerOf = (element) => {
    if (!element) return null;

    const { left, top, width, height } = element.getBoundingClientRect();

    return { x: left + width / 2, y: top + height / 2 };
};

const announce = (form) => {
    const status = form.querySelector("[data-theme-status]");

    if (status) status.textContent = "Tu apariencia se guardó.";
};

const sendPlainly = (form, submitter) => {
    form.dataset.themePlain = "true";
    form.requestSubmit(submitter);
};

for (const form of forms) {
    form.addEventListener("submit", async (event) => {
        if (form.dataset.themePlain) {
            delete form.dataset.themePlain;
            return;
        }

        const data = new FormData(form, event.submitter);
        const sent = Object.keys(CHOICES).filter((name) => data.get(name) in CHOICES[name]);

        if (!sent.length || !window.ticketnodeTheme) {
            return;
        }

        // Este envío lo hace el script: submit-feedback.js no marca el botón como ocupado.
        event.preventDefault();

        for (const name of sent) {
            apply(name, data.get(name), centerOf(event.submitter));
            show(name, data.get(name));
        }

        try {
            const response = await fetch(form.action, {
                method: "POST",
                body: data,
                headers: FETCH,
                credentials: "same-origin",
            });

            if (response.status === 204) {
                announce(form);
                return;
            }

            const answer = response.ok ? await response.json() : null;

            if (answer?.redirect) {
                window.location.assign(answer.redirect);
                return;
            }
        } catch {
            // Sin conexión con el servidor: el envío normal lo dirá.
        }

        sendPlainly(form, event.submitter);
    });
}
