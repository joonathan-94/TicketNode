"""Listado de tickets con búsqueda, filtros, orden y paginación (docs/06,
RN-154).
"""

from dataclasses import dataclass

from flask import render_template, request
from flask_login import current_user, login_required

from ... import settings
from ...catalogs.service import (
    list_categories,
    list_locations,
    list_priorities,
    list_states,
)
from ...configuration import value_of
from ...exports import Export, about_export, download
from ...models.ticket import KIND_CHOICES, TicketKind
from ...query_params import choice_arg, date_arg, int_arg, page_arg, value_arg
from ...security import (
    STAFF_ROLES,
    can_manage_assignments,
    current_actor,
    has_any_role,
)
from ...sla import periods as sla_periods
from ...sla.evaluation import evaluate_tickets_sla
from ...sla.queries import SLA_FILTER_LABELS, parse_filter
from .. import bp
from ..export import COLUMN_NOTES, count_ticket_rows, ticket_table
from ..queries import (
    DEFAULT_SORT,
    DEFAULT_TAB,
    MAX_SEARCH_LENGTH,
    SORT_LABELS,
    SORT_RELEVANCE,
    SORT_RELEVANCE_LABEL,
    SORT_SLA,
    SORT_SLA_LABEL,
    TAB_CLOSED,
    TAB_OPEN,
    UNASSIGNED_VALUE,
    VALID_TABS,
    TicketFilters,
    count_tickets_by_tab,
    list_group_options,
    list_technician_options,
    list_tickets,
    listing_params,
)
from ..saved_views import CURRENT, load_menu, saved_view_url


@bp.get("")
@login_required
def list_tickets_page():
    """Tickets que el usuario puede ver, con búsqueda, filtros y orden.

    La visibilidad la aplica la propia consulta (`list_tickets`). Los valores
    inválidos de la URL se ignoran en lugar de producir un error.
    """
    listing = read_listing()
    is_staff, filters, tab, sort = listing.is_staff, listing.filters, listing.tab, listing.sort
    options = listing.options

    page = page_arg()

    # El mismo instante decide el filtro, las cuentas y las insignias de esta pantalla.
    now = sla_periods.current_time() if is_staff else None

    pagination = list_tickets(
        current_user,
        filters,
        tab=tab,
        sort=sort,
        page=page,
        now=now,
    )
    # El SLA de las filas de la página, en un número fijo de consultas (solo personal).
    slas = (
        evaluate_tickets_sla([t.id for t in pagination.items], now)
        if is_staff
        else {}
    )

    # Lo que deben conservar los enlaces (pestañas, páginas, limpiar...).
    filter_params = listing_params(filters) | {
        "orden": None if sort == listing.default_sort else sort
    }
    # Las vistas guardadas, solo del personal; la abierta viaja como `guardada`.
    saved = load_menu(current_actor(), view_params(listing), int_arg(CURRENT)) if is_staff else None

    if saved and saved.current:
        filter_params[CURRENT] = saved.current.id

    return render_template(
        "tickets/list.html",
        pagination=pagination,
        counts=count_tickets_by_tab(current_user, filters, now),
        tab=tab,
        sort=sort,
        default_sort=listing.default_sort,
        sort_labels=listing.sort_labels,
        sla_labels=SLA_FILTER_LABELS,
        slas=slas,
        filters=filters,
        filter_params=filter_params,
        # La exportación lleva también la pestaña: trae lo que se ve.
        export_params=filter_params | {"vista": tab},
        # Hay búsqueda o filtros activos (la pestaña y el orden no cuentan).
        is_filtered=any(
            value is not None
            for key, value in filter_params.items()
            if key not in ("orden", CURRENT)
        ),
        # "Más filtros" se abre solo si alguno de sus campos está aplicado.
        more_filters_open=any(
            value is not None
            for value in (
                filters.kind,
                filters.category_id,
                filters.location_id,
                filters.created_from,
                filters.created_to,
                filters.closed_from,
                filters.resolved_from,
                filters.resolved_to,
                filters.technician_id,
                filters.group_id,
                filters.unassigned or None,
                filters.active_only or None,
                filters.pending_review or None,
                filters.inactive or None,
            )
        ),
        saved_views=saved,
        saved_view_urls={view.id: saved_view_url(view) for view in saved.views} if saved else {},
        kinds=KIND_CHOICES,
        states=options["states"],
        priorities=options["priorities"],
        categories=options["categories"],
        locations=options["locations"],
        technicians=options["technicians"],
        groups=options["groups"],
        unassigned_value=UNASSIGNED_VALUE,
        is_staff=is_staff,
        can_change_many=can_manage_assignments(current_user),
        # Con 0 días la marca está apagada y la casilla no se ofrece.
        inactive_days=value_of(settings.INACTIVE_TICKET_DAYS),
    )


def view_params(listing) -> dict[str, list[str]]:
    """Lo que se guarda de un listado, ya validado: sus filtros, su pestaña y su orden."""
    params = listing_params(listing.filters) | {
        "vista": listing.tab,
        "orden": None if listing.sort == listing.default_sort else listing.sort,
    }

    return {key: [str(value)] for key, value in params.items() if value is not None}


@dataclass(frozen=True)
class _ListingRequest:
    """Lo que la URL pide al listado, ya validado: lo comparten la pantalla y la
    exportación, así que un archivo exportado trae las filas que se ven."""

    is_staff: bool
    options: dict
    filters: TicketFilters
    tab: str
    sort: str
    sort_labels: dict
    default_sort: str


def read_listing() -> _ListingRequest:
    is_staff = has_any_role(current_user, *STAFF_ROLES)
    options = {
        "states": list_states(),
        "priorities": list_priorities(""),
        "categories": list_categories(""),
        "locations": list_locations(""),
        # Técnico y grupo son solo del personal (el grupo es un dato interno).
        "technicians": list_technician_options() if is_staff else [],
        "groups": list_group_options() if is_staff else [],
    }
    filters = read_listing_filters(is_staff=is_staff, **options)

    tab = request.args.get("vista", DEFAULT_TAB)

    if tab not in VALID_TABS:
        tab = DEFAULT_TAB

    sort_labels = dict(SORT_LABELS)
    default_sort = DEFAULT_SORT

    if filters.query_text:
        sort_labels = {SORT_RELEVANCE: SORT_RELEVANCE_LABEL} | sort_labels
        default_sort = SORT_RELEVANCE

    if is_staff and sla_periods.sla_enabled():
        sort_labels[SORT_SLA] = SORT_SLA_LABEL

    sort = request.args.get("orden")

    if sort not in sort_labels:
        sort = default_sort

    return _ListingRequest(is_staff, options, filters, tab, sort, sort_labels, default_sort)


@bp.get("/export")
@login_required
def export_tickets():
    """El listado tal como se ve (visibilidad, filtros, pestaña y orden), en CSV o XLSX
    (RF-099 a RF-101). Cada exportación queda en la auditoría (RN-180)."""

    def build(_fmt, now):
        listing = read_listing()
        now = now if listing.is_staff else None

        return Export(
            count_ticket_rows(current_user, listing.filters, listing.tab, now),
            lambda: [
                ticket_table(
                    current_user, listing.filters, tab=listing.tab, sort=listing.sort, now=now
                )
            ],
            lambda: about_export(
                "Listado de tickets",
                sla_periods.current_time(),
                _listing_facts(listing),
                notes=COLUMN_NOTES if listing.is_staff else (),
            ),
            listing_params(listing.filters) | {"vista": listing.tab, "orden": listing.sort},
        )

    return download(
        build,
        back="tickets.list_tickets_page",
        what="tickets",
        label="Listado de tickets",
        basename="ticketnode-tickets",
    )


def _listing_facts(listing: _ListingRequest) -> list[tuple[str, str]]:
    """La pestaña y los filtros del listado, con sus nombres, para la hoja del archivo."""
    filters = listing.filters
    chosen = (
        ("Estado", "states", filters.state_id),
        ("Prioridad", "priorities", filters.priority_id),
        ("Categoría", "categories", filters.category_id),
        ("Ubicación", "locations", filters.location_id),
        ("Técnico", "technicians", filters.technician_id),
        ("Grupo", "groups", filters.group_id),
    )
    facts = [("Tickets", {TAB_OPEN: "Abiertos", TAB_CLOSED: "Cerrados"}.get(listing.tab, "Todos"))]
    facts += [("Búsqueda", filters.query_text)] if filters.query_text else []
    facts += [("Tipo", TicketKind(filters.kind).label)] if filters.kind else []

    def name(key, item) -> str:
        if key == "technicians":
            return f"{item.nombre} {item.apellido}"

        return item.nombre_visible if key == "states" else item.nombre

    facts += [
        (label, name(key, item))
        for label, key, chosen_id in chosen
        for item in listing.options[key]
        if item.id == chosen_id
    ]

    for label, first, last in (
        ("Creados", filters.created_from, filters.created_to),
        ("Resueltos", filters.resolved_from, filters.resolved_to),
        ("Cerrados", filters.closed_from, None),
    ):
        if first or last:
            ends = [f"desde el {first:%d-%m-%Y}" if first else "", f"hasta el {last:%d-%m-%Y}" if last else ""]
            facts.append((label, " ".join(filter(None, ends))))

    if filters.sla is not None:
        facts.append(("SLA", SLA_FILTER_LABELS[filters.sla]))

    facts += [
        ("Solo", text)
        for active, text in (
            (filters.unassigned, "sin técnico"),
            (filters.active_only, "en trabajo"),
            (filters.pending_review, "los que esperan tu revisión"),
            (filters.inactive, "sin actividad reciente"),
            (filters.requester_id is not None, "los de un solicitante"),
        )
        if active
    ]

    return [*facts, ("Orden", listing.sort_labels[listing.sort])]


def read_listing_filters(
    *, is_staff, states, priorities, categories, locations, technicians, groups
) -> TicketFilters:
    """Los filtros del listado tal como llegan en la URL de la petición actual. Un valor
    que no corresponde a ninguna opción (o una fecha mal escrita) se ignora.

    Es el camino inverso de `listing_params`: un test comprueba que cada enlace de los
    reportes, leído por aquí, reproduce exactamente los filtros con que se contó."""
    unassigned = is_staff and request.args.get("tecnico") == UNASSIGNED_VALUE

    return TicketFilters(
        query_text=request.args.get("q", "").strip()[:MAX_SEARCH_LENGTH],
        state_id=choice_arg("estado", states),
        priority_id=choice_arg("prioridad", priorities),
        kind=value_arg("tipo", dict(KIND_CHOICES)),
        category_id=choice_arg("categoria", categories),
        location_id=choice_arg("ubicacion", locations),
        created_from=date_arg("desde"),
        created_to=date_arg("hasta"),
        # El SLA es solo del personal: para un Solicitante el parámetro no existe.
        sla=(
            parse_filter(request.args.get("sla"))
            if is_staff and sla_periods.sla_enabled()
            else None
        ),
        technician_id=None if unassigned else choice_arg("tecnico", technicians),
        unassigned=unassigned,
        group_id=choice_arg("grupo", groups),
        active_only=request.args.get("activos") == "1",
        # Solo un Solicitante tiene resoluciones que revisar.
        pending_review=not is_staff and request.args.get("revision") == "1",
        closed_from=date_arg("cerrado_desde"),
        resolved_from=date_arg("resuelto_desde"),
        resolved_to=date_arg("resuelto_hasta"),
        # Como el SLA, solo del personal: para un Solicitante el parámetro no existe.
        inactive=is_staff and request.args.get("sin_actividad") == "1",
        # Solo del personal, como el técnico: para un Solicitante el parámetro no existe.
        requester_id=int_arg("solicitante") if is_staff else None,
    )
