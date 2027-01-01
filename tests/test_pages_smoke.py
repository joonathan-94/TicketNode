"""Humo y presupuesto de consultas de las pantallas, con los 108 tickets de demostración.

Las pruebas de cada módulo cubren sus pantallas con los datos mínimos que arman. Esta recorre
las pantallas con datos realistas (los 108 tickets de `seed-demo-tickets`: cerrados,
resueltos, reabiertos, duplicados, con adjuntos, con SLA vencido o en pausa...) y comprueba
dos cosas que los casos mínimos no ven:

- **Nada se rompe con datos reales.** Una plantilla que falla con una combinación poco común
  (un ticket reabierto con un duplicado y un adjunto, por ejemplo) hace fallar el test: en
  las pruebas las excepciones de la aplicación no se esconden detrás de una página de error.
- **Las consultas están acotadas.** Cada pantalla tiene un presupuesto de consultas a la base
  de datos, con margen sobre lo medido. Si una pantalla empieza a hacer una consulta por
  fila (el clásico N+1), el presupuesto se supera aunque funcione bien con pocos datos.

Los presupuestos son techos con margen, no cifras exactas: lo medido hoy es un listado de 14
o 15 consultas, un detalle de hasta 22 para el personal y de hasta 12 para el Solicitante, y
las pantallas de acción de hasta 23. Si una mejora legítima necesita más, se sube el techo
a conciencia en este archivo.
"""

from collections import Counter

import pytest
from sqlalchemy import event

from src.ticketnode.extensions import db
from src.ticketnode.models import (
    Attachment,
    Grupo,
    Prioridad,
    Ticket,
    TicketEvent,
    TicketHistory,
    TicketRelation,
    TicketRequester,
    TicketTechnician,
    User,
)
from src.ticketnode.seeds.demo_tickets_data import DEMO_TICKETS
from tests.demo_data import DEMO_PASSWORD
from tests.ticket_helpers import login

ROLE_USERS = {
    "SOLICITANTE": "lorena.torres",
    "TECNICO": "diego.soto",
    "SUPERVISOR": "marcela.rojas",
}

# Techos de consultas por petición (ver el docstring del módulo).
# Desde `v2.8.0`, una más en todas: los avisos de incidentes masivos.
BUDGET_PAGE = 21
# Desde `v2.6.0`, una más: quién sigue el ticket y a quién se puede mencionar.
# Desde `v2.8.0`, otra: la prioridad sugerida, solo si el ticket tiene impacto y urgencia.
BUDGET_DETAIL_STAFF = 36
BUDGET_DETAIL_REQUESTER = 18
BUDGET_SCREEN = 30
# El reporte de tickets junta las cifras, los desgloses y las tendencias: una consulta por bloque.
BUDGET_REPORT = 30
# El dashboard del personal reúne seis consultas de la carga de trabajo, los tickets
# prioritarios con su SLA, la actividad y los bloques de rol: es la pantalla más densa.
BUDGET_STAFF_DASHBOARD = 30

PAGES_FOR_EVERYONE = [
    "/dashboard",
    "/tickets",
    "/tickets?vista=todos",
    "/tickets?vista=cerrados",
    "/tickets?sla=vencido&vista=todos",
    "/tickets?orden=sla&vista=todos",
    "/tickets?sla=riesgo&vista=todos",
    "/tickets?tecnico=ninguno&activos=1&vista=todos",
    "/tickets?revision=1&cerrado_desde=2026-11-01&vista=todos",
    "/tickets/new",
    "/knowledge",
    "/knowledge?q=impresora",
    "/help",
    "/search?q=impresora",
    "/help?tema=ticket",
    "/notifications",
    "/notifications?vista=no-leidas",
    "/account",
]
# La carga de trabajo es del personal: el Solicitante recibe 403.
STAFF_PAGES = [
    "/absences",
    "/absences?q=a&quien=yo&cuando=anteriores",
    "/absences/new",
    "/assets",
    "/assets?q=a&tipo=PORTATIL&condicion=OPERATIVO&asignacion=asignado&estado=todos",
    "/assets/new",
    "/assets/import",
    "/projects",
    "/projects?vista=todos&q=a&estado=EN_CURSO&metodologia=KANBAN&visibilidad=PRIVADO&tipo=1",
    "/projects/new",
    "/projects/portfolios",
    "/projects/portfolios?vista=archivados",
    "/projects/templates",
    "/projects/templates?metodologia=KANBAN&vista=archivadas",
    "/my-tasks",
    "/my-tasks?ver=tickets",
    "/my-tasks?ver=hechas",
    "/calendar",
    "/calendar?vista=semana&fecha=2026-11-18",
    "/knowledge/manage",
    "/knowledge/new",
    "/workload",
    "/workload/weekly",
    "/workload/weekly?q=a&grupo=1&proyecto=1",
    "/workload?grupo=1&prioridad=1&estado=1",
    "/workload?q=a&orden=nombre",
    "/reports",
    "/reports?periodo=365&grupo=1&prioridad=1&categoria=1&tecnico=1",
    "/reports?periodo=personalizado&desde=2026-01-01&hasta=2026-11-18",
    "/reports/assets",
    "/reports/assets?periodo=365&tipo=PORTATIL&ubicacion=1",
]
GROUP_PAGES = [
    "/reports/projects",
    "/reports/projects?periodo=365&grupo=1",
    "/groups",
    "/replies",
    "/recurring-tickets",
    "/recurring-tickets/new",
    "/reassign",
    "/projects/overview",
    "/projects/overview?vista=vencidas&grupo=1",
]
ADMIN_PAGES = [
    "/admin",
    "/admin/rules",
    "/admin/rules/new",
    "/users",
    "/users/import",
    "/admin/sla",
    "/admin/sla/calendar",
    "/admin/states",
    "/admin/categories",
    "/admin/priorities",
    "/admin/priority-matrix",
    "/admin/request-forms",
    "/admin/request-forms/new",
    "/admin/locations",
    "/admin/wait-reasons",
    "/admin/project-types",
    "/admin/project-types/new",
    "/admin/task-types",
    "/admin/task-types/new",
    "/admin/settings/proyectos",
    "/admin/sla/deactivate",
    "/admin/settings/seguridad",
    "/admin/settings/cierre",
    "/admin/settings/archivos",
    "/admin/settings/colaboracion",
    "/admin/settings/operacion",
    "/admin/settings/creacion",
    "/admin/settings/activos",
    "/admin/settings/retencion",
    "/admin/notifications",
    "/admin/help",
    "/admin/help/tickets/new",
    "/admin/audit",
    "/admin/audit?vista=accesos",
    "/admin/audit?vista=tickets",
    "/admin/backups",
    "/admin/system",
]

# Quién entra en qué pantallas: 200 si puede, 403 si no.
ALLOWED = {
    "SOLICITANTE": PAGES_FOR_EVERYONE,
    "TECNICO": PAGES_FOR_EVERYONE + STAFF_PAGES,
    "SUPERVISOR": PAGES_FOR_EVERYONE + STAFF_PAGES + GROUP_PAGES,
    "ADMINISTRADOR": PAGES_FOR_EVERYONE + STAFF_PAGES + GROUP_PAGES + ADMIN_PAGES,
}
EVERY_PAGE = PAGES_FOR_EVERYONE + STAFF_PAGES + GROUP_PAGES + ADMIN_PAGES

# Las pantallas de acción de un ticket para el personal. Algunas no corresponden al estado
# del ticket (cerrarlo si ya está cerrado): entonces vuelven al detalle con un aviso.
TICKET_SCREENS = [
    "edit",
    "priority",
    "relations",
    "requesters",
    "assignment",
    "escalate",
    "duplicate",
    "status/start",
    "status/hold",
    "status/resume",
    "status/resolve",
    "status/close",
    "status/close-exceptional",
    "status/reopen",
    "knowledge",
    "assets",
    "tasks/new",
    "project-tasks",
    "project-tasks?q=a",
]


class QueryCounter:
    """Cuenta las consultas que la aplicación manda a la base de datos."""

    def __init__(self):
        self.count = 0

    def __enter__(self):
        event.listen(db.engine, "before_cursor_execute", self._count)

        return self

    def __exit__(self, *exc):
        event.remove(db.engine, "before_cursor_execute", self._count)

    def _count(self, *_args):
        self.count += 1


def sign_in(client, role, make_user):
    if role == "ADMINISTRADOR":
        login(client, make_user("ADMINISTRADOR", username="admin_smoke"))
    else:
        login(client, {"username": ROLE_USERS[role], "password": DEMO_PASSWORD})


def get(client, url):
    """GET con el número de consultas que costó."""
    with client.application.app_context(), QueryCounter() as counter:
        response = client.get(url)

    return response, counter.count


def all_ticket_numbers(client):
    with client.application.app_context():
        return [
            number
            for number in db.session.scalars(db.select(Ticket.public_id).order_by(Ticket.id))
        ]


def one_of_each_kind(client):
    """Un ticket por cada situación distinta de la demostración: su estado, cómo se cerró, si
    tiene grupo, cuántos técnicos y solicitantes, y si tiene relaciones, archivos o una
    reapertura. Lo que muestra una pantalla depende de eso: dos tickets en la misma situación
    recorren las mismas ramas, y abrirlos todos solo repetía."""
    with client.application.app_context():
        technicians = _tickets_with(TicketTechnician, TicketTechnician.fecha_desasignacion.is_(None))
        requesters = _tickets_with(TicketRequester, TicketRequester.fecha_retiro.is_(None))
        files = _tickets_with(Attachment)
        reopened = _tickets_with(
            TicketHistory, TicketHistory.tipo_evento == TicketEvent.TICKET_REABIERTO.value
        )
        related = {
            ticket_id
            for pair in db.session.execute(
                db.select(TicketRelation.ticket_origen_id, TicketRelation.ticket_destino_id)
            )
            for ticket_id in pair
        }
        kinds = {}

        for ticket in db.session.scalars(db.select(Ticket).order_by(Ticket.id)):
            kind = (
                ticket.estado_id,
                ticket.motivo_cierre_id,
                ticket.grupo_id is None,
                technicians[ticket.id],
                requesters[ticket.id],
                ticket.id in files,
                ticket.id in reopened,
                ticket.id in related,
            )
            kinds.setdefault(kind, ticket.public_id)

    # Si la demostración se empobreciera, esto dejaría de ser un recorrido con datos variados.
    assert len(kinds) >= 25

    return list(kinds.values())


def _tickets_with(model, *conditions):
    """Cuántas filas de `model` tiene cada ticket."""
    return Counter(db.session.scalars(db.select(model.ticket_id).where(*conditions)))


def visible_to(client, username):
    """Los tickets que un Solicitante debe ver, por la regla de siempre y sin usar las
    funciones de la aplicación: los que creó y aquellos donde es solicitante vigente."""
    with client.application.app_context():
        user_id = db.session.scalar(db.select(User.id).where(User.username == username))
        created = set(
            db.session.scalars(
                db.select(Ticket.public_id).where(Ticket.creado_por_usuario_id == user_id)
            )
        )
        requested = set(
            db.session.scalars(
                db.select(Ticket.public_id)
                .join(TicketRequester, TicketRequester.ticket_id == Ticket.id)
                .where(
                    TicketRequester.solicitante_id == user_id,
                    TicketRequester.fecha_retiro.is_(None),
                )
            )
        )

    return created | requested


# --- Pantallas generales ---------------------------------------------------------------


@pytest.mark.parametrize("role", list(ALLOWED))
def test_every_page_answers_as_expected_for_each_role(seeded, client, make_user, role):
    sign_in(client, role, make_user)

    for url in EVERY_PAGE:
        response, queries = get(client, url)
        expected = 200 if url in ALLOWED[role] else 403

        assert response.status_code == expected, f"{role} {url}"
        budget = (
            BUDGET_STAFF_DASHBOARD
            if url == "/dashboard" and role != "SOLICITANTE"
            else BUDGET_REPORT
            if url.startswith("/reports")
            else BUDGET_PAGE
        )

        assert queries <= budget, f"{role} {url} hizo {queries} consultas"


def test_a_listing_costs_the_same_with_few_or_many_tickets(seeded, client, make_user):
    # Con los 108 tickets de la demostración el listado hace las mismas consultas que con
    # una página: no hay una consulta por fila (el techo de arriba lo vigila de forma
    # general; esto lo comprueba entre páginas).
    sign_in(client, "SUPERVISOR", make_user)

    _first, on_first_page = get(client, "/tickets?vista=todos")
    _second, on_second_page = get(client, "/tickets?vista=todos&page=2")

    assert on_first_page == on_second_page


# --- Detalle de todos los tickets ------------------------------------------------------------


@pytest.mark.parametrize("role", ["TECNICO", "SUPERVISOR", "ADMINISTRADOR"])
def test_the_staff_opens_every_ticket(seeded, client, make_user, role):
    sign_in(client, role, make_user)

    if role == "SUPERVISOR":
        numbers = all_ticket_numbers(client)

        assert len(numbers) == len(DEMO_TICKETS)
    else:
        numbers = one_of_each_kind(client)

    for number in numbers:
        response, queries = get(client, f"/tickets/{number}")

        assert response.status_code == 200, f"{role} #{number}"
        assert queries <= BUDGET_DETAIL_STAFF, f"{role} #{number} hizo {queries} consultas"


def test_a_requester_opens_exactly_their_own_tickets(seeded, client, make_user):
    sign_in(client, "SOLICITANTE", make_user)
    own = visible_to(client, ROLE_USERS["SOLICITANTE"])

    # La demostración da a cada persona unos pocos tickets: ni todos ni ninguno.
    assert 0 < len(own) < 30

    for number in all_ticket_numbers(client):
        response, queries = get(client, f"/tickets/{number}")

        assert response.status_code == (200 if number in own else 404), f"#{number}"
        assert queries <= BUDGET_DETAIL_REQUESTER, f"#{number} hizo {queries} consultas"


# --- Pantallas de acción -------------------------------------------------------------------------


@pytest.mark.parametrize("screen", TICKET_SCREENS)
def test_every_action_screen_opens_for_every_kind_of_ticket(seeded, client, make_user, screen):
    sign_in(client, "SUPERVISOR", make_user)

    for number in one_of_each_kind(client):
        url = f"/tickets/{number}/{screen}"
        response, queries = get(client, url)

        # Abre la pantalla, o vuelve al detalle (o a «Relaciones», en el caso de
        # cerrar como duplicado) con un aviso si la acción ya no corresponde: ticket
        # cerrado, otro estado... Nunca un error ni el login.
        assert response.status_code in (200, 302), url

        if response.status_code == 302:
            back_to = (f"/tickets/{number}", f"/tickets/{number}/relations")

            assert response.headers["Location"].endswith(back_to), url

        assert queries <= BUDGET_SCREEN, f"{url} hizo {queries} consultas"


def test_every_attachment_downloads_as_a_file(seeded, client, make_user):
    sign_in(client, "SUPERVISOR", make_user)

    with client.application.app_context():
        attachments = [
            (attachment.ticket.public_id, attachment.id)
            for attachment in db.session.scalars(
                db.select(Attachment).where(Attachment.activo.is_(True))
            )
        ]

    assert attachments, "la demostración debe traer adjuntos"

    for number, attachment_id in attachments:
        response = client.get(f"/tickets/{number}/attachments/{attachment_id}/download")

        assert response.status_code == 200
        assert response.headers["Content-Disposition"].startswith("attachment")
        assert response.headers["X-Content-Type-Options"] == "nosniff"


# --- Pantallas de detalle de la administración -------------------------------------------------


def test_the_administration_detail_screens_open_with_bounded_queries(
    seeded, client, make_user
):
    sign_in(client, "ADMINISTRADOR", make_user)

    with client.application.app_context():
        urls = [f"/groups/{group_id}" for group_id in db.session.scalars(db.select(Grupo.id))]

        for user_id in db.session.scalars(db.select(User.id)):
            urls += [f"/users/{user_id}", f"/users/{user_id}/edit"]

        urls += [
            f"/admin/sla/priorities/{priority_id}/edit"
            for priority_id in db.session.scalars(db.select(Prioridad.id))
        ]

    assert len(urls) > 20

    for url in urls:
        response, queries = get(client, url)

        assert response.status_code == 200, url
        assert queries <= BUDGET_SCREEN, f"{url} hizo {queries} consultas"
