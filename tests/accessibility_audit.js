// La auditoría de accesibilidad de cada pantalla (tests/test_browser.py; entrega 4 de v0.9.0).
// Se ejecuta en un navegador de verdad y devuelve lo que no cumple, por tipo:
// - contrast: un texto visible por debajo de AA (4,5:1; 3:1 si es grande), contra el fondo que
//   resulta de mezclar las capas de sus ancestros. Lo deshabilitado no cuenta (WCAG 1.4.3);
// - focus: un control que no cambia nada visible al recibir el foco del teclado;
// - weakFocus: un anillo de foco que no llega a 3:1 contra su fondo;
// - small: un control de menos de 24 x 24 px demasiado cerca de otro (WCAG 2.5.8, con sus
//   excepciones: dentro de un texto, una casilla con su etiqueta, el enlace «Saltar al
//   contenido» y el espaciado);
// - unlabeled: un campo de formulario sin nombre (ni etiqueta ni aria-label).
//
// Lo que depende de los colores se mide en los dos temas, sin recargar (`contrast (oscuro)`...).
// El contraste, en ambos antes de mover el foco: algo abierto puede cerrarse al perderlo. Si con
// eso desaparece un control que en el claro sí se midió, se informa (`lost`) en vez de callarlo.
() => {
    const root = document.documentElement;
    const ATTRIBUTES = ['data-wd-theme', 'data-bs-theme'];
    const initial = ATTRIBUTES.map((name) => root.getAttribute(name));
    // Los colores de llegada, no los de una transición a medias (al cambiar de tema, cada
    // botón hace la suya).
    const wear = (values) => {
        ATTRIBUTES.forEach((name, i) => root.setAttribute(name, values[i]));
        document.getAnimations().forEach((a) => a.finish());
    };
    const THEMES = [['', ['light', 'light']], [' (oscuro)', ['dark', 'dark']]];
    const found = {};
    const parse = (value) => {
        const match = value && value.match(/rgba?\(([^)]+)\)/);
        if (!match) return null;
        const parts = match[1].split(/[\s,/]+/).filter(Boolean).map(Number);
        return [parts[0], parts[1], parts[2], parts.length > 3 ? parts[3] : 1];
    };
    const over = (top, bottom) => {
        const a = top[3];
        return [0, 1, 2].map((i) => top[i] * a + bottom[i] * (1 - a)).concat(1);
    };
    const luminance = (c) => {
        const [r, g, b] = c.slice(0, 3).map((v) => {
            v /= 255;
            return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
        });
        return 0.2126 * r + 0.7152 * g + 0.0722 * b;
    };
    const ratio = (a, b) => {
        const [x, y] = [luminance(a), luminance(b)].sort((p, q) => q - p);
        return (x + 0.05) / (y + 0.05);
    };
    const hidden = (el) => !el.checkVisibility() || el.closest('.visually-hidden, [aria-hidden="true"]');
    const inactive = (el) => el.closest(':disabled, [aria-disabled="true"], .disabled, fieldset:disabled')
        || el.closest('.form-check')?.querySelector('input:disabled')
        || (el.closest('label[for]') && document.getElementById(el.closest('label[for]').htmlFor)?.disabled);
    // El fondo efectivo: las capas de los ancestros, mezcladas de abajo arriba.
    const background = (el) => {
        const layers = [];
        for (let node = el; node; node = node.parentElement) {
            const style = getComputedStyle(node);
            if (style.backgroundImage !== 'none' && !style.backgroundImage.startsWith('url(')) return null;
            const color = parse(style.backgroundColor);
            if (color && color[3] > 0) layers.push(color);
            if (color && color[3] === 1) break;
            // Un <dialog> modal está en la capa superior: debajo no tiene a sus antepasados,
            // sino su velo (`::backdrop`) sobre la página. Sin esto, el visor de imágenes, que
            // es transparente, se medía contra el fondo claro de la página.
            if (node.matches('dialog:modal')) {
                const veil = getComputedStyle(node, '::backdrop');
                const tint = parse(veil.backgroundColor);
                if (tint) layers.push([...tint.slice(0, 3), tint[3] * Number(veil.opacity)]);
                layers.push(parse(getComputedStyle(document.body).backgroundColor));
                break;
            }
        }
        return layers.reverse().reduce((bottom, top) => over(top, bottom), [255, 255, 255, 1]);
    };
    const opacity = (el) => {
        let value = 1;
        for (let node = el; node; node = node.parentElement) value *= Number(getComputedStyle(node).opacity);
        return value;
    };
    const describe = (el) => {
        const chain = [];
        for (let n = el; n && n !== document.body && chain.length < 5; n = n.parentElement)
            chain.push(`${n.tagName.toLowerCase()}${n.id ? '#' + n.id : ''}.${[...n.classList].slice(0, 3).join('.')}`);
        return chain.join(' < ');
    };

    const texts = [...document.querySelectorAll('body *')]
        .map((el) => [el, [...el.childNodes].filter((n) => n.nodeType === 3).map((n) => n.textContent).join('').trim()])
        .filter(([el, text]) => text && !hidden(el) && !inactive(el));
    for (const [theme, values] of THEMES) {
        wear(values);
        const contrast = found[`contrast${theme}`] = [];
        for (const [el, text] of texts) {
            const style = getComputedStyle(el);
            const bg = background(el);
            const fg = parse(style.color);
            if (!bg || !fg) continue;
            const shown = opacity(el);
            // Lo que terminó de desvanecerse y está por ocultarse ya no se ve.
            if (!shown) continue;
            fg[3] *= shown;
            const size = parseFloat(style.fontSize);
            const large = size >= 24 || (size >= 18.66 && Number(style.fontWeight) >= 700);
            const value = ratio(over(fg, bg), bg);
            if (value < (large ? 3 : 4.5)) contrast.push(`${describe(el)} «${text.slice(0, 30)}» ${value.toFixed(2)}`);
        }
    }

    const watched = ['outline-style', 'outline-color', 'outline-width', 'box-shadow', 'border-top-color', 'background-color', 'text-decoration-line'];
    // Con un modal abierto, lo que queda detrás no se puede pulsar ni enfocar.
    const modal = [...document.querySelectorAll('dialog:modal')].at(-1);
    const focusables = [...document.querySelectorAll('a[href], button, input:not([type=hidden]), select, textarea, summary, [tabindex]:not([tabindex="-1"])')]
        // Lo que quedó inerte detrás de un panel a pantalla completa no se puede pulsar ni enfocar.
        .filter((el) => !hidden(el) && !inactive(el) && !el.closest('[inert]') && (!modal || modal.contains(el)));
    // El tamaño y la etiqueta no dependen del tema: se miden una vez, antes de mover el foco.
    Object.assign(found, geometry(focusables));

    const measured = new Set();
    for (const [theme, values] of THEMES) {
        wear(values);
        const focus = found[`focus${theme}`] = [];
        const weakFocus = found[`weakFocus${theme}`] = [];
        for (const el of focusables) {
            // Si ya tenía el foco, primero se le quita, para comparar: lo tiene un campo con
            // `autofocus`, y lo recupera la cruz de la barra lateral del celular cada vez que se
            // enfoca algo de fuera (la trampa de foco de Bootstrap). Antes se saltaba, y así esa
            // cruz nunca se medía. Al quitarlo empieza una transición: se termina antes de medir.
            if (document.activeElement === el) {
                el.blur();
                document.getAnimations().forEach((a) => a.finish());
            }
            const before = watched.map((p) => getComputedStyle(el).getPropertyValue(p));
            el.focus({ focusVisible: true });
            document.getAnimations().forEach((a) => a.finish());
            const after = watched.map((p) => getComputedStyle(el).getPropertyValue(p));
            if (document.activeElement === el) measured.add(theme + focusables.indexOf(el));
            if (document.activeElement === el && before.every((v, i) => v === after[i])) focus.push(describe(el));
            else if (document.activeElement === el) {
                // El anillo: el contorno o, si no hay, el primer color de la sombra; contra el fondo.
                const style = getComputedStyle(el);
                const ring = style.outlineStyle !== 'none' && parseFloat(style.outlineWidth) >= 1
                    ? parse(style.outlineColor) : parse(style.boxShadow);
                const bg = background(el.parentElement || el);
                if (ring && bg) {
                    const value = ratio(over(ring, bg), bg);
                    if (value < 3) weakFocus.push(`${describe(el)} ${value.toFixed(2)}`);
                }
            }
            el.blur();
        }
    }
    found.lost = focusables
        .filter((el, i) => measured.has(`${i}`) && !measured.has(` (oscuro)${i}`))
        .map(describe);
    wear(initial);

    return found;

    function geometry(focusables) {
        // Los controles de menos de 24 x 24 px (WCAG 2.2, 2.5.8); los enlaces dentro de un texto no cuentan.
        const small = focusables
            // Excepciones de WCAG: el enlace «Saltar al contenido» (crece con el foco), una casilla
            // con su etiqueta (la etiqueta también recibe el clic) y un enlace dentro de un texto.
            .filter((el) => !el.classList.contains('visually-hidden-focusable'))
            .filter((el) => !(el.matches('input[type=checkbox], input[type=radio]') && el.labels && el.labels.length))
            .filter((el) => !(el.tagName === 'A' && !el.classList.contains('btn')
                && el.parentElement.textContent.trim().length > el.textContent.trim().length + 2))
            .map((el) => [el, el.getBoundingClientRect()])
            .filter(([, box]) => box.width < 24 || box.height < 24)
            // La excepción de espaciado: un círculo de 24 px centrado en el control no toca ningún
            // otro control.
            .filter(([el, box]) => {
                const cx = box.left + box.width / 2, cy = box.top + box.height / 2;
                return focusables.some((other) => {
                    if (other === el || other.contains(el) || el.contains(other)) return false;
                    const r = other.getBoundingClientRect();
                    if (!r.width || !r.height) return false;
                    const dx = Math.max(r.left - cx, 0, cx - r.right), dy = Math.max(r.top - cy, 0, cy - r.bottom);
                    return Math.hypot(dx, dy) < 12;
                });
            })
            .map(([el, box]) => `${describe(el)} ${Math.round(box.width)}x${Math.round(box.height)}`);
        const unlabeled = [...document.querySelectorAll('input:not([type=hidden]):not([type=submit]):not([type=button]), select, textarea')]
            .filter((el) => !hidden(el))
            .filter((el) => !(el.labels && el.labels.length) && !el.getAttribute('aria-label') && !el.getAttribute('aria-labelledby'))
            .map(describe);
        return { small, unlabeled };
    }
}
