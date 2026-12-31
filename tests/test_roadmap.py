"""La geometría de la hoja de ruta (docs/06, RN-242): sin base de datos."""

from datetime import date
from types import SimpleNamespace

import pytest

from src.ticketnode.projects.roadmap import MAX_BANDS, draw_roadmap

TODAY = date(2026, 12, 27)


def milestone(day: date, done=False):
    return SimpleNamespace(fecha_fin=day, terminada=done)


def item(start=None, end=None, *, until=None, percent=0, counts=True, milestones=()):
    return SimpleNamespace(
        start=start, end=end, until=until, percent=percent, counts=counts,
        milestones=list(milestones),
    )  # fmt: skip


def labels(roadmap) -> list[str | None]:
    return [band.label for band in roadmap.bands]


def test_without_dates_there_is_nothing_to_draw():
    assert draw_roadmap([], TODAY) is None
    assert draw_roadmap([item()], TODAY) is None


def test_a_few_months_are_shown_by_month():
    undated = item()
    roadmap = draw_roadmap([item(date(2026, 11, 16), date(2027, 2, 8)), undated], TODAY)

    assert (roadmap.start, roadmap.end) == (date(2026, 11, 1), date(2027, 2, 28))
    # El año, en la primera y cuando cambia.
    assert labels(roadmap) == ["nov 2026", "dic", "ene 2027", "feb"]
    assert roadmap.bands[0].x == 0 and roadmap.bands[-1].x + roadmap.bands[-1].width == pytest.approx(100, abs=0.01)
    assert roadmap.undated == [undated] and len(roadmap.lanes) == 1


def test_a_short_project_does_not_fill_the_whole_width():
    roadmap = draw_roadmap([item(date(2026, 12, 1), date(2026, 12, 9))], TODAY)
    assert (roadmap.start, roadmap.end) == (date(2026, 12, 1), date(2027, 2, 28))
    assert roadmap.lanes[0].bar == (0, 10.0)


@pytest.mark.parametrize(
    ("start", "end", "expected"),
    [
        (date(2026, 1, 1), date(2026, 6, 30), ["ene 2026", "feb", "mar", "abr", "may", "jun"]),
        # Con un mes más, por trimestres enteros.
        (date(2026, 2, 1), date(2026, 8, 5), ["T1 2026", "T2", "T3"]),
        (date(2026, 11, 1), date(2028, 4, 30), ["T4 2026", "T1 2027", "T2", "T3", "T4", "T1 2028", "T2"]),
        (date(2026, 1, 1), date(2028, 12, 31), ["2026", "2027", "2028"]),
        (date(2000, 1, 1), date(2029, 12, 31), ["2000", "2005", "2010", "2015", "2020", "2025"]),
    ],
)
def test_the_divisions_follow_the_length(start, end, expected):
    assert labels(draw_roadmap([item(start, end)], TODAY)) == expected


def test_any_range_fits():
    """Cien años de rangos: pocas divisiones, seguidas y sin huecos."""
    for months in range(1, 1200, 7):
        year, month = divmod(2000 * 12 + 4 + months, 12)
        roadmap = draw_roadmap([item(date(2000, 5, 20), date(year, month + 1, 3))], TODAY)
        assert 1 <= len(roadmap.bands) <= MAX_BANDS + 1, months
        assert any(labels(roadmap)), months
        edge = 0

        for band in roadmap.bands:
            assert band.x == pytest.approx(edge, abs=0.01) and band.width > 0, months
            edge = band.x + band.width

        assert edge == pytest.approx(100, abs=0.01), months


def test_the_progress_covers_that_part_of_the_bar():
    started = date(2026, 12, 1)
    lanes = draw_roadmap(
        [
            item(started, date(2027, 1, 14), percent=40),
            item(started, date(2027, 1, 14), percent=100),
            item(started, date(2027, 1, 14)),
            # Uno cancelado muestra sus fechas, no su avance.
            item(started, date(2027, 1, 14), percent=40, counts=False),
        ],
        TODAY,
    ).lanes

    assert lanes[0].bar == (0, 50.0)
    assert [lane.done for lane in lanes] == [(0, 20.0), (0, 50.0), None, None]


def test_what_goes_past_its_end():
    [lane] = draw_roadmap([item(date(2026, 12, 1), date(2026, 12, 9), until=date(2026, 12, 18))], TODAY).lanes
    assert (lane.bar, lane.tail) == ((0, 10.0), (10.0, 10.0))


def test_one_day_can_still_be_seen():
    roadmap = draw_roadmap(
        [item(date(2020, 1, 1), date(2029, 12, 31)), item(date(2029, 12, 31), date(2029, 12, 31))],
        TODAY,
    )
    x, width = roadmap.lanes[1].bar
    assert width == 0.8 and x + width <= 100


def test_the_milestones_and_their_color():
    marks = [
        milestone(date(2026, 12, 1), done=True), milestone(date(2026, 12, 26)), milestone(TODAY), milestone(date(2027, 1, 5)),
    ]  # fmt: skip
    span = date(2026, 12, 1), date(2027, 1, 31)
    [lane] = draw_roadmap([item(*span, milestones=marks)], TODAY).lanes

    assert [mark.kind for mark in lane.marks] == ["done", "late", "next", "next"]
    assert lane.marks[0].x == 0 and lane.marks[0].x < lane.marks[1].x < lane.marks[2].x


def test_a_milestone_outside_the_project_widens_the_map():
    roadmap = draw_roadmap(
        [item(date(2026, 12, 1), date(2026, 12, 9), milestones=[milestone(date(2027, 4, 2))])], TODAY
    )
    assert roadmap.end == date(2027, 4, 30)


def test_only_the_next_months():
    before = item(date(2026, 9, 1), date(2026, 11, 30))
    across = item(date(2026, 11, 1), date(2027, 5, 31), percent=50, milestones=[milestone(date(2026, 11, 15), True)])
    after = item(date(2027, 3, 1), date(2027, 4, 1))
    roadmap = draw_roadmap([before, across, after], TODAY, "3")

    assert (roadmap.start, roadmap.end) == (date(2026, 12, 1), date(2027, 2, 28))
    assert [lane.item for lane in roadmap.lanes] == [across]
    assert roadmap.outside == [before, after]
    # La barra sigue por los dos lados: el dibujo la corta.
    x, width = roadmap.lanes[0].bar
    assert x < 0 and x + width > 100 and roadmap.lanes[0].marks == []


def test_a_year_from_the_middle_of_a_quarter():
    roadmap = draw_roadmap([item(TODAY, TODAY)], TODAY, "12")
    # Diciembre es angosto para llevar nombre: el año va en la primera que lo tiene.
    assert labels(roadmap) == [None, "T1 2027", "T2", "T3", "T4"]


def test_today_only_if_it_is_there():
    assert draw_roadmap([item(date(2026, 12, 1), date(2026, 12, 9))], TODAY).today == pytest.approx(28.889, abs=0.01)
    assert draw_roadmap([item(date(2027, 5, 1), date(2027, 9, 9))], TODAY).today is None
