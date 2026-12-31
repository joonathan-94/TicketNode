// El tema (claro u oscuro), el tamaño del texto y el contraste, antes de pintar la página.
//
// Es el segundo script clásico (no módulo) de TicketNode, junto a sidebar-state.js, y por la misma
// razón: se carga en el <head> de layouts/base.html, sin `defer`, para que `data-wd-theme` y
// `data-bs-theme` queden puestos antes del primer pintado. Si se pusieran al final de la página,
// cada navegación parpadearía con el tema equivocado. Va en base.html (y no en app.html) para
// que también lo apliquen el Login, el cambio de contraseña y las páginas de error.
//
// La elección es «light», «dark» o «system» (el que pida el sistema operativo, con
// `prefers-color-scheme`; también lo que vale sin elección o con un valor desconocido).
// Sale de dos lugares:
//   - con sesión, del servidor: el layout la escribe en `data-wd-theme-choice` (la guarda la
//     cuenta, `usuarios.preferencia_tema`), y aquí se copia al navegador;
//   - sin sesión (el Login, una página de error), de esa copia (`localStorage`, clave
//     `ticketnode.theme`): así se respeta la elección de la última persona que entró.
//
// Se escriben los dos atributos: `data-wd-theme` es el que leen los tokens de app.css y
// `data-bs-theme`, el que Bootstrap 5.3 usa para su propio modo oscuro (la flecha de los
// <select>, las casillas...). El selector (common/theme-switch.js) cambia la elección sin
// recargar con `window.ticketnodeTheme.choose(...)`.
//
// El tamaño del texto (`data-wd-text`) y el contraste (`data-wd-contrast`) siguen el mismo camino:
// los escribe el servidor y, sin sesión, salen de la copia del navegador.
//
// Al cambiar con la página abierta, el tema nuevo se abre en un círculo desde el botón que lo eligió
// (o se funde, si lo cambió el sistema operativo). Lo dibuja el navegador con una View Transition y
// el movimiento está en app.css; aquí solo se dice desde dónde y hasta dónde. Sin ella, o con
// «reducir movimiento», el tema cambia en el acto.
(function () {
    var KEY = "ticketnode.theme";
    var CHOICES = ["light", "dark", "system"];
    var READING = {
        text: { key: "ticketnode.text", choices: ["normal", "large", "xlarge"] },
        contrast: { key: "ticketnode.contrast", choices: ["normal", "high"] },
    };
    var root = document.documentElement;
    var media = window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : null;
    var choice = root.getAttribute("data-wd-theme-choice");

    var remember = function (value, key) {
        try {
            window.localStorage.setItem(key || KEY, value);
        } catch {
            // Sin almacenamiento (modo privado, bloqueado): vale solo para esta página.
        }
    };

    if (CHOICES.indexOf(choice) !== -1) {
        remember(choice);
    } else {
        try {
            choice = window.localStorage.getItem(KEY);
        } catch {
            choice = null;
        }
    }

    if (CHOICES.indexOf(choice) === -1) {
        choice = "system";
    }

    var read = function (name, value) {
        if (READING[name].choices.indexOf(value) !== -1) {
            root.setAttribute("data-wd-" + name, value);
            remember(value, READING[name].key);
        }
    };

    Object.keys(READING).forEach(function (name) {
        var stored = root.getAttribute("data-wd-" + name);

        if (!stored) {
            try {
                stored = window.localStorage.getItem(READING[name].key);
            } catch {
                stored = null;
            }
        }

        read(name, stored);
    });

    var calm = window.matchMedia ? window.matchMedia("(prefers-reduced-motion: reduce)") : null;
    var running = null;

    var current = function () {
        if (choice === "system") {
            return media && media.matches ? "dark" : "light";
        }

        return choice;
    };

    var apply = function () {
        root.setAttribute("data-wd-theme", current());
        root.setAttribute("data-bs-theme", current());
    };

    // Mientras cambia, ningún elemento anima su color por su cuenta: llegarían a destiempo.
    var done = function () {
        running = null;
        root.classList.remove("is-changing-theme", "is-revealing-theme");
    };

    var change = function (origin) {
        if (root.getAttribute("data-wd-theme") === current()) {
            return;
        }

        root.classList.add("is-changing-theme");

        if (!document.startViewTransition || document.hidden || (calm && calm.matches)) {
            apply();
            // Aplica los colores nuevos antes de devolver a cada elemento sus transiciones.
            root.getBoundingClientRect();
            done();
            return;
        }

        root.classList.toggle("is-revealing-theme", Boolean(origin));

        if (origin) {
            // Hasta la esquina más lejana.
            var reach = Math.hypot(
                Math.max(origin.x, window.innerWidth - origin.x),
                Math.max(origin.y, window.innerHeight - origin.y)
            );

            root.style.setProperty("--theme-x", origin.x + "px");
            root.style.setProperty("--theme-y", origin.y + "px");
            root.style.setProperty("--theme-reach", Math.ceil(reach) + "px");
        }

        var transition = document.startViewTransition(apply);
        var finish = function () {
            // Si ya empezó otro cambio, lo termina él.
            if (running === transition) {
                done();
            }
        };

        running = transition;
        // Rechaza si otro cambio lo interrumpe: el tema se aplicó igual.
        transition.ready.catch(function () {});
        transition.finished.then(finish, finish);
    };

    apply();

    // «Según el sistema» sigue al sistema operativo también con la página abierta (por
    // ejemplo, cuando el equipo pasa solo a oscuro al anochecer).
    if (media && media.addEventListener) {
        media.addEventListener("change", function () {
            if (choice === "system") {
                change(null);
            }
        });
    }

    window.ticketnodeTheme = {
        // El tamaño del texto («text») o el contraste («contrast»). Lo que se dibuja según el
        // ancho (el cronograma, los gráficos) se vuelve a medir.
        read: function (name, value) {
            if (root.getAttribute("data-wd-" + name) !== value) {
                read(name, value);
                window.dispatchEvent(new Event("resize"));
            }
        },

        // `origin`: el punto de la ventana ({ x, y }) desde donde se abre el tema nuevo.
        choose: function (value, origin) {
            if (CHOICES.indexOf(value) === -1) {
                return;
            }

            choice = value;
            root.setAttribute("data-wd-theme-choice", value);
            remember(value);
            change(origin || null);
        },
    };
})();
