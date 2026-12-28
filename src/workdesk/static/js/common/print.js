// Los botones de imprimir. Sin JavaScript no se ven: queda la orden del navegador.
for (const button of document.querySelectorAll("[data-print]")) {
    button.hidden = false;
    button.addEventListener("click", () => window.print());
}
