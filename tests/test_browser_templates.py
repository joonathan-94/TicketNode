"""Las plantillas de proyecto en un navegador de verdad (docs/06, RN-209). Qué guarda cada una y
quién puede cambiarla está en `test_project_templates.py`."""

import re

import pytest

from src.ticketnode.extensions import db
from src.ticketnode.models import PlantillaProyecto, Proyecto, User
from src.ticketnode.projects.service import create_project
from src.ticketnode.seeds.demo_templates import seed_demo_templates
from tests import test_browser, test_browser_gantt
from tests.test_browser import expect, horizontal_overflow, inspect

browser = test_browser.browser
live_server = test_browser.live_server
plan = test_browser_gantt.plan


@pytest.fixture()
def gallery(app, plan):
    """Las seis plantillas de la demostración y un proyecto de Marcela sin nada."""
    with app.app_context():
        lead = db.session.scalar(db.select(User).where(User.username == "marcela.rojas"))
        seed_demo_templates(lead)
        project = create_project(
            {"nombre": "Proyecto vacío", "metodologia": "KANBAN"}, actor=lead, member_ids=[]
        )
        db.session.commit()
        ids = dict(db.session.execute(db.select(PlantillaProyecto.nombre, PlantillaProyecto.id)).all())

        return {"templates": ids, "project": project.public_id}


@pytest.fixture()
def visitor(gallery, live_server, browser):
    problems = []

    def go(path="/projects/templates", *, width=1280, height=1000):
        page, seen = test_browser.open_page(browser, live_server)
        page.set_default_timeout(10_000)
        problems.append(seen)
        page.set_viewport_size({"width": width, "height": height})
        test_browser.enter(page, "marcela.rojas")
        test_browser.visit(page, path)

        return page

    yield go

    assert [error for seen in problems for error in seen.errors] == []


@pytest.mark.parametrize("width", [1280, 390])
def test_the_screens_pass_the_checks(visitor, gallery, width):
    page = visitor(width=width)
    template = gallery["templates"]["Renovación de equipos"]

    for path in (
        "/projects/templates",
        "/projects/templates?vista=archivadas",
        f"/projects/templates/{template}",
        f"/projects/templates/{template}/edit",
        f"/projects/new?plantilla={template}",
        f"/projects/{gallery['project']}/template",
    ):
        test_browser.visit(page, path)
        assert (path, inspect(page)) == (path, {})
        assert (path, horizontal_overflow(page)) == (path, [])


def test_each_thumbnail_stays_inside_its_frame(visitor):
    page = visitor()
    outside = page.locator(".template-thumb").evaluate_all(
        """all => all.flatMap((svg) => {
            const frame = svg.getBoundingClientRect();
            return [...svg.children].map((bar) => bar.getBoundingClientRect())
                .filter((box) => box.left < frame.left || box.right > frame.right
                    || box.top < frame.top || box.bottom > frame.bottom || box.width < 3)
                .map((box) => `${box.left} ${box.right}`);
        })"""
    )

    assert page.locator(".template-thumb").count() == 6
    assert outside == []


def test_from_the_gallery_to_the_gantt(app, visitor):
    page = visitor("/projects/new")
    page.get_by_role("link", name="Usar una plantilla").click()
    page.get_by_role("link", name="Clásico", exact=True).click()
    expect(page.locator(".template-card")).to_have_count(4)
    page.get_by_role("link", name=re.compile("Usar esta plantilla.*Migración")).click()
    page.get_by_label("Nombre").fill("Servidor de archivos")
    page.get_by_label("Inicio previsto").fill("2027-03-01")
    page.get_by_role("button", name="Crear proyecto").click()
    page.wait_for_url(re.compile(r"/projects/\d+$"))
    page.get_by_role("link", name="Gantt").click()
    expect(page.get_by_text("Servidor antiguo apagado").first).to_be_visible()

    with app.app_context():
        project = db.session.scalar(db.select(Proyecto).where(Proyecto.nombre == "Servidor de archivos"))
        assert project.fecha_fin.isoformat() == "2027-03-16"


def test_saving_a_project_from_its_menu(visitor, gallery):
    page = visitor(f"/projects/{gallery['project']}")
    page.locator(".action-menu > summary", has_text="Más acciones").click()
    page.get_by_role("link", name="Guardar como plantilla").click()
    page.get_by_label("Nombre").fill("Mejora continua")
    page.get_by_role("button", name="Guardar plantilla").click()
    page.get_by_label("Reemplazar la plantilla «Mejora continua»").check()
    page.get_by_role("button", name="Guardar plantilla").click()
    expect(page.get_by_role("heading", name="Mejora continua")).to_be_visible()
    expect(page.get_by_text("No trae etiquetas.")).to_be_visible()
