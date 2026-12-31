"""El celular y el dedo en un navegador de verdad: filtros plegados, gestos y tamaños de toque."""

import pytest

from tests import test_browser
from tests.test_browser import PHONE_UA, expect, sign_in_as
from tests.test_browser_motion import finish

browser = test_browser.browser
live_server = test_browser.live_server

# Un gesto de verdad, con eventos táctiles: baja el dedo, lo mueve por pasos y lo levanta.
SWIPE = """([selector, dx, dy]) => {
    const target = document.querySelector(selector);
    const box = target.getBoundingClientRect();
    const [x, y] = [box.left + box.width / 2, box.top + 20];
    const fire = (type, step) => {
        const touch = new Touch({ identifier: 1, target, clientX: x + dx * step, clientY: y + dy * step });
        const touches = type === "touchend" ? [] : [touch];
        target.dispatchEvent(new TouchEvent(type, {
            touches, changedTouches: [touch], bubbles: true, cancelable: true,
        }));
    };
    fire("touchstart", 0);
    [0.25, 0.5, 1].forEach((step) => fire("touchmove", step));
    fire("touchend", 1);
}"""


@pytest.fixture()
def phone(seeded, live_server, browser, make_user):
    contexts = []

    def go(url, width=390, role="ADMINISTRADOR", **options):
        context = browser.new_context(
            base_url=live_server.url,
            user_agent=PHONE_UA,
            viewport={"width": width, "height": 844},
            is_mobile=True,
            has_touch=True,
            **options,
        )
        contexts.append(context)
        page = context.new_page()
        page.errors = []
        page.on("pageerror", lambda error: page.errors.append(str(error)))
        page.on("console", lambda m: page.errors.append(m.text) if m.type == "error" else None)
        sign_in_as(page, role, make_user)
        page.goto(url)

        return page

    yield go

    for context in contexts:
        context.close()


@pytest.mark.parametrize("url", ["/tickets?vista=todos", "/users", "/admin/audit", "/workload"])
def test_the_filters_fold_behind_a_button_on_a_phone(phone, url):
    page = phone(url)
    form = page.locator("form[data-filter-fold]")
    button = form.get_by_role("button", name="Filtros")

    expect(form.locator("input[type=search]")).to_be_visible()
    expect(form.locator("select").first).to_be_hidden()
    expect(button).to_have_attribute("aria-expanded", "false")
    button.tap()
    expect(form.locator("select").first).to_be_visible()
    expect(form.locator("button[type=submit]")).to_be_visible()
    expect(button).to_have_attribute("aria-expanded", "true")
    button.tap()
    expect(form.locator("select").first).to_be_hidden()
    assert page.errors == []


def test_the_button_says_how_many_filters_are_on(phone):
    page = phone("/tickets?vista=todos")
    badge = page.locator("[data-filter-count]")

    expect(badge).to_be_hidden()
    page.get_by_role("button", name="Filtros").tap()
    page.locator("select[name=prioridad]").select_option(index=1)

    with page.expect_navigation():
        page.locator("form[data-filter-fold] button[type=submit]").tap()

    expect(badge).to_have_text("1")


def test_the_search_still_works_with_the_filters_folded(phone):
    page = phone("/users")
    page.locator("form[data-filter-fold] input[type=search]").fill("nadie-se-llama-así")

    with page.expect_navigation():
        page.keyboard.press("Enter")

    expect(page.locator("main table")).to_have_count(0)


def test_nothing_folds_on_a_wide_screen_nor_without_javascript(phone):
    page = phone("/users", width=1024)

    expect(page.locator("[data-filter-toggle]")).to_be_hidden()
    expect(page.locator("form[data-filter-fold] select").first).to_be_visible()

    page = phone("/tickets", role="SUPERVISOR", java_script_enabled=False)

    expect(page.locator("[data-filter-toggle]")).to_be_hidden()
    expect(page.locator("form[data-filter-fold] select").first).to_be_visible()


@pytest.mark.parametrize("motion", ["no-preference", "reduce"])
def test_the_side_menu_closes_by_swiping_it_away(phone, motion):
    page = phone("/dashboard", reduced_motion=motion)
    menu = page.get_by_label("Menú de navegación")

    page.get_by_label("Abrir menú").tap()
    expect(menu).to_have_class("offcanvas-lg offcanvas-start sidebar-panel show")

    # Un gesto vertical es para desplazarlo: no lo cierra.
    page.evaluate(SWIPE, [".sidebar-panel", 0, -200])
    page.wait_for_timeout(400)
    expect(menu).to_be_visible()

    page.evaluate(SWIPE, [".sidebar-panel", -200, 0])
    expect(menu).to_be_hidden()
    assert page.errors == []


def test_a_window_opens_from_below_and_closes_by_dragging_its_header(phone):
    page = phone("/tickets/1")
    dialog = page.locator("dialog.confirm-modal")
    page.locator("a[data-confirm-modal]:visible").first.tap()

    expect(dialog).to_be_visible()
    finish(page)
    box = dialog.bounding_box()
    assert (box["x"], box["width"]) == (0, 390)
    assert round(box["y"] + box["height"]) == 844

    page.evaluate(SWIPE, ["dialog[open] .confirm-modal__header", 0, 400])
    expect(dialog).to_be_hidden()
    assert page.errors == []


@pytest.mark.parametrize("url", ["/dashboard", "/tickets?vista=todos", "/tickets/1", "/reports"])
def test_what_is_tapped_has_room_for_a_finger_and_no_field_zooms(phone, url):
    page = phone(url)

    assert page.evaluate(
        """() => [...document.querySelectorAll(".btn, .chip, input, select, textarea")]
            .filter((item) => item.checkVisibility() && !item.matches(".btn-check, [type=file], [type=checkbox]"))
            .filter((item) => item.offsetHeight < 38
                || (!item.matches(".btn, .chip") && parseFloat(getComputedStyle(item).fontSize) < 16))
            .map((item) => item.outerHTML.slice(0, 120))"""
    ) == []
    assert page.evaluate("document.documentElement.scrollWidth") == 390
