"""Las tendencias de los reportes: flujo, pendientes, antigüedad, primera respuesta, horas de
llegada, conclusiones y variaciones (docs/06, RN-258 a RN-261)."""

from dataclasses import replace
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select

from src.ticketnode import settings
from src.ticketnode.configuration import save_setting
from src.ticketnode.extensions import db
from src.ticketnode.models import Categoria, Ticket, User
from src.ticketnode.reports import ReportFilters, build_report, preset_period
from src.ticketnode.reports.charts import (
    WEEKDAY_NAMES,
    arrival_rows,
    block_name,
    columns_chart,
    count_delta,
    flow_chart,
    heat_level,
    percent_delta,
    sparkline,
    time_delta,
)
from src.ticketnode.reports.insights import MAX_FINDINGS, find_insights
from src.ticketnode.reports.queries import Comparison, Compliance, Count
from src.ticketnode.reports.trends import (
    Arrivals,
    FirstResponse,
    build_flow,
    build_service,
    build_trends,
)
from src.ticketnode.sla.evaluation import evaluate_tickets_sla
from src.ticketnode.tickets.queries import TAB_ALL, list_tickets
from tests.demo_data import NOW
from tests.ticket_helpers import person

TODAY = NOW.date()


def user(username="marcela.rojas"):
    return db.session.scalar(db.select(User).where(User.username == username))


def filters(days=90, **extra):
    return ReportFilters(preset_period(days, TODAY), **extra)


def total(listing) -> int:
    return list_tickets(user(), listing, tab=TAB_ALL, now=NOW).total


# --- Flujo y pendientes ------------------------------------------------------------------


@pytest.mark.parametrize("days", [7, 30, 90, 365])
def test_the_flow_adds_up_to_the_report_and_ends_in_what_is_pending(seeded, app, days):
    with app.app_context():
        report = build_report(user(), filters(days), now=NOW)
        trends = build_trends(user(), filters(days), now=NOW)
        flow = trends.flow

        assert flow.daily == (days <= 31)
        assert sum(row.created.value for row in flow.rows) == report.created.current.value
        assert sum(row.resolved.value for row in flow.rows) == report.resolved.current.value
        # Hoy, lo pendiente es lo que muestra el listado de tickets en trabajo.
        assert flow.pending == trends.pending.value == total(trends.pending.listing) > 0


def test_the_pending_of_each_day_is_what_was_not_finished_that_night(seeded, app):
    with app.app_context():
        flow = build_flow(user(), filters(30), NOW)
        tickets = db.session.scalars(select(Ticket)).all()

        for row in flow.rows[:-1]:
            night = datetime.combine(row.last + timedelta(days=1), datetime.min.time(), NOW.tzinfo)
            expected = sum(
                1
                for ticket in tickets
                if ticket.fecha_creacion < night
                and ((end := ticket.fecha_resolucion or ticket.fecha_cierre) is None or end >= night)
            )
            assert row.pending == expected, row.last


def test_every_day_and_age_leads_to_its_list(seeded, app):
    with app.app_context():
        category = db.session.scalar(db.select(Categoria.id).where(Categoria.nombre == "Redes"))

        for chosen in (filters(7), filters(90, category_id=category)):
            trends = build_trends(user(), chosen, now=NOW)
            counts = [count for row in trends.flow.rows for count in (row.created, row.resolved)]
            counts += [row.count for row in trends.ages]

            for count in counts:
                assert total(count.listing) == count.value

            assert sum(row.count.value for row in trends.ages) == trends.pending.value


# --- Primera respuesta y horas de llegada ------------------------------------------------


def test_the_first_response_agrees_with_the_sla_of_each_ticket(seeded, app):
    with app.app_context():
        chosen = filters(90)
        response = build_trends(user(), chosen, now=NOW).response
        ids = list(db.session.scalars(select(Ticket.id)))
        found = [item for item in evaluate_tickets_sla(ids, NOW).values() if item and item.response_due_at]
        late = sum(1 for item in found if item.response_overdue)

        assert response.late == late > 0
        assert 0 < response.on_time <= len(found) - late
        assert response.answered > 0 and response.median_seconds > 0


def test_the_arrivals_are_every_ticket_created(seeded, app):
    with app.app_context():
        arrivals = build_trends(user(), filters(365), now=NOW).arrivals
        created = build_report(user(), filters(365), now=NOW).created.current.value

    assert sum(map(sum, arrivals.grid)) == created
    day, block = arrivals.peak
    assert arrivals.grid[day][block] == arrivals.largest
    assert [name for name, _cells in arrival_rows(arrivals)] == list(WEEKDAY_NAMES)


def test_no_arrivals_have_no_peak():
    assert Arrivals([[0] * 12 for _ in range(7)]).peak is None


def test_with_the_sla_off_the_response_says_nothing_about_deadlines(seeded, app, make_user):
    admin = make_user("ADMINISTRADOR", username="admin_tendencias")

    with app.app_context():
        save_setting(settings.SLA_ENABLED, False, actor=person(admin["id"]))
        db.session.commit()
        response = build_trends(user(), filters(), now=NOW).response
        service = build_service(user(), filters(), NOW)

        assert response.answered > 0 and response.percent is None
        assert service.compliance is service.compliance_before is None


def test_a_requester_has_no_trends(seeded, app):
    with app.app_context(), pytest.raises(PermissionError):
        build_trends(user("lorena.torres"), filters(), now=NOW)


# --- El último mes, en el dashboard ------------------------------------------------------


def test_the_dashboard_says_the_same_as_the_report(seeded, app):
    with app.app_context():
        report = build_report(user(), filters(30), now=NOW)
        service = build_service(user(), filters(30), NOW)

        assert service.resolution == report.resolution.current
        assert service.resolution_before == report.resolution.previous
        assert service.compliance == report.compliance
        assert service.compliance_before == report.compliance_before


# --- Lo que conviene mirar ---------------------------------------------------------------


def _with(report, trends, **changes):
    """Las conclusiones con esas cifras cambiadas."""
    names = set(report.__dataclass_fields__)

    return find_insights(
        replace(report, **{key: value for key, value in changes.items() if key in names}),
        replace(trends, **{key: value for key, value in changes.items() if key not in names}),
    )


def _compliance(met, missed):
    return Compliance(Count(met, None), Count(missed, None))


@pytest.fixture()
def demo(seeded, app):
    with app.app_context():
        yield build_report(user(), filters(), now=NOW), build_trends(user(), filters(), now=NOW)


def test_there_are_at_most_four_and_the_worst_goes_first(demo):
    found = _with(*demo, compliance=_compliance(50, 50), compliance_before=_compliance(90, 10))

    assert 0 < len(found) <= MAX_FINDINGS
    assert found[0].level == "bad"
    assert found[0].text == "El cumplimiento del SLA bajó 40 puntos, a 50 %."
    assert all(finding.icon for finding in found)


def test_a_change_with_few_cases_is_not_commented(demo):
    found = _with(*demo, compliance=_compliance(1, 4), compliance_before=_compliance(5, 0))

    assert not any("cumplimiento" in finding.text for finding in found)


def test_an_improvement_is_told_as_good(demo):
    found = _with(*demo, compliance=_compliance(95, 5), compliance_before=_compliance(80, 20))

    assert ("good", "El cumplimiento del SLA subió 15 puntos, a 95 %.") in [
        (finding.level, finding.text) for finding in found
    ]


def test_without_a_previous_period_no_category_grew(demo):
    report, trends = demo
    nothing = Comparison(report.created.current, Count(0, None))

    assert not any("creció" in item.text for item in _with(report, trends, created=nothing))


def test_no_finding_names_a_person(demo):
    names = [part for item in db.session.scalars(db.select(User)) for part in (item.apellido, item.username)]
    texts = " ".join(finding.text for finding in find_insights(*demo))

    assert texts and not [name for name in names if name in texts]


# --- Variaciones -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("current", "previous", "good", "text", "tone"),
    [
        (120, 100, None, "+20 %", "neutral"),
        (120, 100, "up", "+20 %", "good"),
        (120, 100, "down", "+20 %", "bad"),
        (80, 100, "down", "-20 %", "good"),
        (100, 100, "up", "Sin cambios", "neutral"),
        # Más allá de 200 %, o desde casi nada, se dice cuántos.
        (100, 10, "up", "+90", "good"),
        (9, 4, "up", "+5", "neutral"),
        (9, 0, "down", "+9", "neutral"),
    ],
)
def test_the_change_in_a_count_says_if_it_is_good(current, previous, good, text, tone):
    delta = count_delta(Comparison(Count(current, None), Count(previous, None)), good)

    assert (delta.text, delta.tone) == (text, tone)


def test_a_time_is_better_when_it_goes_down():
    assert time_delta(3600, 7200, 20).tone == "good"
    assert time_delta(7200, 3600, 20).tone == "bad"
    assert time_delta(3600, 3610, 20).text == "Sin cambios"


def test_a_percentage_changes_in_points():
    assert percent_delta(81, 80, 20).text == "+1 punto"
    assert (percent_delta(70, 80, 20).text, percent_delta(70, 80, 20).tone) == ("-10 puntos", "bad")


def test_averages_of_a_few_cases_are_not_compared():
    assert time_delta(3600, 7200, 4) is None
    assert percent_delta(80, 0, 1) is None
    assert time_delta(None, 7200, 20) is None
    assert percent_delta(80, None, 20) is None


# --- Los dibujos -------------------------------------------------------------------------


def test_a_response_rate_only_reaches_the_extremes_when_it_is_exact():
    assert FirstResponse(300, 1.0, 299, 1).percent == 99
    assert FirstResponse(300, 1.0, 1, 299).percent == 1
    assert FirstResponse(3, 1.0, 3, 0).percent == 100
    assert FirstResponse(3, 1.0, 0, 0).percent is None


def test_the_heat_goes_from_nothing_to_the_largest():
    levels = [heat_level(value, 20) for value in range(21)]

    assert levels[0] == 0 and levels[1] == 1 and levels[-1] == 5
    assert levels == sorted(levels)
    assert heat_level(0, 0) == 0


def test_a_block_is_named_by_its_hours():
    assert block_name(7) == "14 a 16 h"


def test_a_sparkline_needs_a_shape_to_show():
    assert sparkline([1, None, 2]) is None
    assert sparkline([4, 4, 4, 4]) is None
    assert sparkline([1, 3, 2]).startswith("M")


def test_the_flow_chart_has_both_lines(seeded, app):
    with app.app_context():
        chart = flow_chart(build_flow(user(), filters(30), NOW))

    assert [line.name for line in chart.lines] == ["Creados", "Resueltos"]


def test_columns_without_values_are_not_drawn():
    assert columns_chart(["a"], ["a"], ("Vidas útiles", [0]), ("Garantías", [0])) is None
