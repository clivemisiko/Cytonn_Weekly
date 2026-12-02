"""A chart's lines read from the history store (charts/store_series.py): the window, confirmed points only, the week's
ceiling, and each defect.  Invented points only."""

from datetime import date, timedelta

import pytest

from cytonn_weekly.charts import store_series as ss
from cytonn_weekly.history import store

SPEC = ss.TBILL_YIELDS
FRIDAY = date(2026, 11, 27)


@pytest.fixture
def path(tmp_path):
    return tmp_path / "history.db"


def put(path, subject, day, value="8.5", confirmed=True):
    store.record(path, key=SPEC.key, subject=subject, unit="pct", section="fixed_income", cadence="week", label="T-bill yield",
                 as_of=day.isoformat(), week_ending=(day - timedelta(days=3)).isoformat(), value=value, origin="fetched",
                 source_kind="source", source_ref=f"https://x/{day}.pdf", **({"confirmed_by": store.FETCHED} if confirmed else {}))


def fill(path, first=date(2024, 11, 4), last=date(2026, 11, 30), skip=(), subjects=SPEC.subjects, **kw):
    day = first
    while day <= last:
        if day not in skip:
            for s in subjects:
                put(path, s, day, **kw)
        day += timedelta(days=7)


def kinds(series):
    return [(d.kind, d.blocking) for d in series.defects]


def test_the_window_starts_on_the_first_of_the_report_month_two_years_back():
    assert ss.window_start(SPEC, FRIDAY) == date(2024, 11, 1)
    assert ss.window_start(SPEC, date(2026, 12, 4)) == date(2024, 12, 1)


def test_a_full_store_gives_three_lines_in_drawing_order_and_no_defect(path):
    fill(path)
    got = ss.read_store_series(path, SPEC, FRIDAY)
    assert got.drawn and got.defects == ()
    assert [l.subject for l in got.lines] == ["91-day", "182-day", "364-day"]
    line = got.lines[0]
    assert line.points[0].day == date(2024, 11, 4) and line.latest.day == date(2026, 11, 30)
    assert line.latest.source == "https://x/2026-11-30.pdf"


def test_points_before_the_window_and_after_the_weeks_value_dates_are_not_read(path):
    fill(path, first=date(2024, 9, 2), last=date(2026, 12, 14))
    got = ss.read_store_series(path, SPEC, FRIDAY)
    days = [p.day for p in got.lines[0].points]
    assert days[0] >= date(2024, 11, 1) and days[-1] == date(2026, 11, 30)   # not 7 Dec: after the week's window


def test_an_unconfirmed_point_is_not_read(path):
    fill(path)
    put(path, "91-day", date(2026, 12, 7), confirmed=False)
    got = ss.read_store_series(path, SPEC, date(2026, 12, 4))
    assert got.lines[0].latest.day == date(2026, 11, 30) and not got.drawn   # nothing confirmed for that week


def test_a_stale_series_is_blocking_and_says_which_date_is_newest(path):
    fill(path, last=date(2026, 11, 23))
    got = ss.read_store_series(path, SPEC, FRIDAY)
    assert not got.drawn
    stale = [d for d in got.defects if d.kind == ss.STALE]
    assert len(stale) == 3 and "2026-11-23" in stale[0].message and "2026-11-28" in stale[0].message


def test_a_missing_tenor_and_too_few_points_are_blocking(path):
    fill(path, subjects=("91-day", "182-day"))
    got = ss.read_store_series(path, SPEC, FRIDAY)
    assert not got.drawn and any("364-day" in d.message and "no confirmed points" in d.message for d in got.defects)
    short = ss.read_store_series(path, ss.StoreSpec(**{**SPEC.__dict__, "min_points": 500}), FRIDAY)
    assert any("too few" in d.message for d in short.defects)


def test_a_gap_is_listed_by_date_and_does_not_stop_the_chart(path):
    fill(path, skip={date(2025, 3, 3), date(2025, 3, 10)})
    got = ss.read_store_series(path, SPEC, FRIDAY)
    assert got.drawn
    gap = [d for d in got.defects if "gap" in d.message]
    assert len(gap) == 3 and gap[0].cells == ("2025-03-17",) and not gap[0].blocking


def test_lines_that_do_not_share_their_dates_are_noted_not_blocking(path):
    fill(path)
    put(path, "91-day", date(2025, 3, 5))      # an extra point on one line only
    got = ss.read_store_series(path, SPEC, FRIDAY)
    assert got.drawn and any("do not share their dates" in d.message and "2025-03-05" in d.message for d in got.defects)


def test_a_closed_week_draws_to_the_latest_point_and_says_so(path):
    fill(path, last=date(2026, 11, 23))          # the chart wants a point dated 28 Nov or later
    got = ss.read_store_series(path, SPEC, FRIDAY, closed=True)
    assert got.drawn
    notes = [d for d in got.defects if d.kind == ss.STALE]
    assert len(notes) == 3 and not any(d.blocking for d in notes)
    assert "market was closed" in notes[0].message and "2026-11-23" in notes[0].message and "chart ends there" in notes[0].message


def test_a_closed_week_does_not_excuse_a_store_that_is_more_than_a_week_behind(path):
    fill(path, last=date(2026, 11, 16))          # 12 days older than the 28 Nov the chart wants
    got = ss.read_store_series(path, SPEC, FRIDAY, closed=True)
    assert not got.drawn and all(d.blocking for d in got.defects if d.kind == ss.STALE)


def test_an_open_week_with_the_same_gap_is_still_stale(path):
    fill(path, last=date(2026, 11, 23))
    assert not ss.read_store_series(path, SPEC, FRIDAY, closed=False).drawn
