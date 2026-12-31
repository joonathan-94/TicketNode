// Los botones de imprimir. Sin JavaScript no se ven: queda la orden del navegador.
for (const button of document.querySelectorAll("[data-print]")) {
    button.hidden = false;
    button.addEventListener("click", () => window.print());
}

// En papel, siempre con el tema claro: también al imprimir desde el menú del navegador.
const page = document.documentElement;
let theme = null;

window.addEventListener("beforeprint", () => {
    theme = page.getAttribute("data-wd-theme");
    page.removeAttribute("data-wd-theme");
});

window.addEventListener("afterprint", () => {
    if (theme) page.setAttribute("data-wd-theme", theme);
});
