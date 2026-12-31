"""El movimiento en un navegador de verdad (docs/11, sección 33): el tema se abre desde su botón, lo
que se cierra se desvanece con su contenido y una tarjeta se desliza hasta su nuevo lugar.

Para mirar a mitad de camino sin depender de la velocidad del equipo, `slow` alarga los tokens de
duración de la página y `finish` lleva cada animación a su final."""

import pytest

from tests import test_browser, test_browser_gantt, test_browser_views
from tests.test_browser import expect, open_page
from tests.test_browser_gantt import bar, option, row
from tests.test_browser_views import column

browser = test_browser.browser
live_server = test_browser.live_server
project = test_browser_views.project
visitor = test_browser_views.visitor
plan = test_browser_gantt.plan
gantt = test_browser_gantt.visitor

THEME_BUTTON = ".user-menu [data-bs-toggle='dropdown']"


def slow(page):
    page.evaluate(
        """() => ["fast", "normal", "enter", "theme", "gantt"].forEach((name) =>
            document.documentElement.style.setProperty(`--wd-duration-${name}`, "60000ms"))"""
    )


def finish(page):
    page.evaluate("() => document.getAnimations().forEach((animation) => animation.finish())")


def running(page) -> list[str]:
    """Las animaciones con nombre que hay en marcha."""
    return page.evaluate("() => document.getAnimations().map((each) => each.animationName).filter(Boolean)")


def choose_theme(page, label):
    page.locator(THEME_BUTTON).click()
    finish(page)
    button = page.locator(".theme-switch").get_by_role("button", name=label)
    box = button.bounding_box()

    with page.expect_response("**/account/theme"):
        button.click()

    # El menú se cierra al elegir: dónde estaba el botón se mide antes.
    return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2


def test_the_new_theme_opens_from_its_button_in_one_piece(visitor):
    page = visitor("/board")
    slow(page)
    center = choose_theme(page, "Oscuro")
    html = page.locator("html")

    expect(html).to_have_attribute("data-wd-theme", "dark")
    page.wait_for_function("() => document.getAnimations().some((a) => a.animationName === 'wd-theme-reveal')")
    # Ni la barra lateral ni la superior cambian por su cuenta, ni un color va por detrás.
    assert running(page).count("wd-theme-reveal") == 1
    assert page.evaluate(
        """() => {
            const names = [".app-sidebar", ".app-topbar"].map((selector) =>
                getComputedStyle(document.querySelector(selector)).viewTransitionName);
            const late = document.getAnimations().filter((each) => each instanceof CSSTransition);
            return [...names, late.length];
        }"""
    ) == ["none", "none", 0]
    origin = page.evaluate(
        """() => ["x", "y"].map((axis) =>
            Number.parseFloat(document.documentElement.style.getPropertyValue(`--theme-${axis}`)))"""
    )
    assert origin == pytest.approx(center, abs=1)

    # Al terminar no queda nada puesto: las pantallas vuelven a tener su transición de siempre.
    finish(page)
    page.wait_for_function("() => !document.documentElement.className.includes('theme')")


def test_changing_the_theme_twice_in_a_row_leaves_the_last_one(visitor):
    page = visitor("/board")
    page.evaluate(
        """() => {
            window.ticketnodeTheme.choose("dark", { x: 10, y: 10 });
            window.ticketnodeTheme.choose("light", { x: 10, y: 10 });
            window.ticketnodeTheme.choose("dark");
        }"""
    )

    page.wait_for_function("() => !document.documentElement.className.includes('theme')")
    assert page.get_attribute("html", "data-wd-theme") == "dark"
    assert page.get_attribute("html", "data-bs-theme") == "dark"


def test_with_reduced_motion_the_theme_changes_at_once(visitor):
    page = visitor("/board")
    page.emulate_media(reduced_motion="reduce")

    assert page.evaluate(
        """() => {
            window.ticketnodeTheme.choose("dark", { x: 10, y: 10 });
            const { wdTheme } = document.documentElement.dataset;
            return [wdTheme, document.documentElement.className.includes("theme"), document.getAnimations().length];
        }"""
    ) == ["dark", False, 0]


def test_the_menu_fades_where_it_was(visitor):
    page = visitor("/board")
    menu = page.locator(".user-menu .dropdown-menu")
    page.locator(THEME_BUTTON).click()
    finish(page)
    before = menu.bounding_box()
    slow(page)
    page.keyboard.press("Escape")

    expect(page.locator(THEME_BUTTON)).to_have_attribute("aria-expanded", "false")
    assert menu.bounding_box() == before
    finish(page)
    expect(menu).to_be_hidden()


def test_what_closes_fades_with_its_content(project, visitor):
    page = visitor("/board")
    panel, modal = page.locator(".task-panel"), page.locator("dialog.confirm-modal")

    page.locator(f"#tarea-{project.printer} [data-open-task]").click()
    expect(panel).to_be_visible()
    finish(page)
    slow(page)
    page.keyboard.press("Escape")
    # Todavía se ve, con lo suyo, pero ya no recibe clics; y el foco volvió a la tarjeta.
    expect(panel).to_contain_text("Reemplazar la impresora")
    assert panel.evaluate("(element) => getComputedStyle(element).pointerEvents") == "none"
    expect(page.locator(f"#tarea-{project.printer} [data-open-task]")).to_be_focused()
    finish(page)
    expect(panel).to_be_hidden()
    expect(panel).to_be_empty()

    page.locator(f"#tarea-{project.printer}").get_by_role("link", name="Mover").click()
    expect(modal).to_be_visible()
    finish(page)
    page.keyboard.press("Escape")
    expect(modal).not_to_have_attribute("open", "")
    expect(modal.get_by_role("button", name="En revisión")).to_be_visible()
    finish(page)
    expect(modal).to_be_hidden()
    expect(modal.locator(".confirm-modal__body")).to_be_empty()


def test_reopening_a_modal_that_is_leaving_keeps_the_new_content(project, visitor):
    page = visitor("/board")
    modal = page.locator("dialog.confirm-modal")
    move = page.locator(f"#tarea-{project.printer}").get_by_role("link", name="Mover")
    move.click()
    expect(modal).to_be_visible()
    slow(page)
    page.keyboard.press("Escape")
    move.evaluate("(link) => link.click()")
    expect(modal).to_have_attribute("open", "")
    finish(page)

    expect(modal.locator("form")).to_have_count(1)
    expect(modal.get_by_role("button", name="En revisión")).to_be_visible()


@pytest.mark.parametrize("motion", ["no-preference", "reduce"])
def test_a_card_slides_from_where_it_was(project, visitor, motion):
    page = visitor("/board", height=1400)
    page.emulate_media(reduced_motion=motion)
    page.evaluate(
        """() => {
            window.__slides = [];
            const animate = Element.prototype.animate;
            Element.prototype.animate = function (frames, timing) {
                window.__slides.push([this.id, Number.parseFloat(frames[0].translate), timing.duration]);
                return animate.call(this, frames, timing);
            };
        }"""
    )
    card = page.locator(f"#tarea-{project.printer}")
    before = card.bounding_box()["x"]
    card.get_by_role("link", name="Mover").click()
    page.locator("dialog.confirm-modal").get_by_role("button", name="En revisión").click()
    expect(column(page, "En revisión")).to_contain_text("Reemplazar la impresora")
    expect(page.locator("[data-live]")).not_to_have_attribute("aria-busy", "true")
    finish(page)
    slides = {name: (x, duration) for name, x, duration in page.evaluate("window.__slides")}

    if motion == "reduce":
        assert slides == {}
        return

    distance, duration = slides[f"tarea-{project.printer}"]
    assert distance == pytest.approx(before - card.bounding_box()["x"], abs=1)
    assert duration == 260


def test_the_login_also_fades_when_the_system_changes(live_server, browser):
    """Sin nadie que pulse un botón, el tema se funde: no hay un punto desde donde abrirse."""
    page, problems = open_page(browser, live_server)
    page.goto("/login")
    slow(page)
    page.emulate_media(color_scheme="dark")
    expect(page.locator("html")).to_have_attribute("data-wd-theme", "dark")
    assert "wd-theme-reveal" not in running(page)
    finish(page)
    page.wait_for_function("() => !document.documentElement.className.includes('theme')")
    assert problems.errors == []


def test_a_modal_that_saved_stops_working_while_it_leaves(project, visitor):
    """Su botón decía «Procesando…», girando: al irse, ya no hay nada en marcha sin fin."""
    page = visitor("/board", height=1400)
    page.locator(f"#tarea-{project.printer}").get_by_role("link", name="Mover").click()
    modal = page.locator("dialog.confirm-modal")
    expect(modal).to_have_attribute("open", "")
    finish(page)
    slow(page)
    # Con las duraciones alargadas, Playwright nunca lo vería quieto.
    modal.get_by_role("button", name="En revisión").evaluate("(button) => button.click()")
    expect(modal).not_to_have_attribute("open", "")

    expect(modal.locator(".spinner-border")).to_be_visible()
    assert "spinner-border" not in running(page)
    finish(page)
    expect(modal).to_be_hidden()


# --- El logo del inicio de sesión ---------------------------------------------------------------


@pytest.mark.parametrize("width", [1280, 390])
def test_the_login_logo_writes_itself_once_and_rests_as_drawn(live_server, browser, width):
    page, problems = open_page(browser, live_server)
    page.set_viewport_size({"width": width, "height": 844})
    page.goto("/login")
    logo = page.locator(".brand-motion:visible")

    expect(logo).to_have_count(1)
    expect(logo).to_have_attribute("aria-label", "TicketNode")
    assert {"brand-write", "brand-ticket", "brand-stub", "brand-ping"} <= set(running(page))
    # Ninguna dura para siempre.
    assert page.evaluate("() => document.getAnimations().every((a) => Number.isFinite(a.effect.getComputedTiming().endTime))")
    finish(page)
    check = logo.locator(".brand-check").evaluate(
        "(path) => [getComputedStyle(path).strokeDasharray, getComputedStyle(path).opacity]"
    )
    assert check == ["none", "1"]
    assert problems.errors == []


def test_with_reduced_motion_the_login_logo_is_still(live_server, browser):
    page, problems = open_page(browser, live_server)
    page.emulate_media(reduced_motion="reduce")
    page.goto("/login")
    page.locator(".brand-motion:visible").hover()

    assert page.evaluate("document.getAnimations().length") == 0
    assert problems.errors == []


# --- El Gantt -----------------------------------------------------------------------------------


def test_the_gantt_bars_change_place_and_length_and_the_arrows_are_drawn(plan, gantt):
    page = gantt()
    assert "gantt-draw" in running(page)
    finish(page)
    option(page, "Días").click()
    finish(page)
    number = plan.of("Comprar bases")
    box = bar(page, number).locator(".gantt-bar__box").first
    old = box.bounding_box()["width"]
    slow(page)
    option(page, "Semanas").click()

    # A mitad de camino el largo nuevo todavía no está puesto.
    assert box.bounding_box()["width"] == pytest.approx(old, abs=2)
    finish(page)
    assert box.bounding_box()["width"] < old * 0.7


def test_pointing_at_a_row_lights_it_without_drawing_everything_again(plan, gantt):
    page = gantt()
    number = plan.of("Comprar bases")
    row(page, number).hover()

    expect(page.locator(".gantt-band.is-on")).to_have_count(1)
    assert not {"gantt-draw", "gantt-grow"} & set(running(page))
    page.mouse.move(0, 0)
    expect(page.locator(".gantt-band.is-on")).to_have_count(0)
