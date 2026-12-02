"""The 91-day yield growth chart's bars (charts/store_series.py, ``monthly_changes``): each month's average 91-day yield, by
value date, less the month before's, in basis points.  Invented points only."""

from datetime import date, timedelta
from decimal import Decimal

from cytonn_weekly.charts import store_series as ss
from tests.test_store_series import put

SPEC = ss.TBILL_GROWTH
FRIDAY = date(2026, 11, 27)


def mondays(first, last):
    day = first
    while day <= last:
        yield day
        day += timedelta(days=7)


def fill(path, first=date(2025, 9, 1), last=date(2026, 11, 30), skip=(), value=lambda d: "8"):
    for day in mondays(first, last):
        if day not in skip:
            put(path, "91-day", day, value=value(day))


def bars(path, week=FRIDAY):
    series = ss.read_store_series(path, SPEC, week)
    return series, ss.monthly_changes(series)


def test_the_window_reaches_back_far_enough_for_the_first_change():
    assert ss.window_start(SPEC, FRIDAY) == date(2025, 9, 1)
    assert ss.window_start(ss.TBILL_YIELDS, FRIDAY) == date(2024, 11, 1)     # unchanged for the yields chart


def test_thirteen_bars_ending_with_the_month_so_far(tmp_path):
    path = tmp_path / "h.db"
    fill(path)
    series, (got, defects) = bars(path)
    assert series.drawn and defects == ()
    assert [b.label for b in got][:2] == ["Nov-25", "Dec-25"] and got[-1].label == "Nov MTD"
    assert len(got) == 13 and [b.to_date for b in got].count(True) == 1
    assert "Sept-26" in [b.label for b in got]


def test_each_bar_is_the_month_average_less_the_month_before_in_bps(tmp_path):
    path = tmp_path / "h.db"
    # October 2025 averages 8.00; November 2025 has 8.00, 8.10, 8.20, 8.30 (average 8.15): +15.0 bps
    nov = {date(2025, 11, 3): "8.0", date(2025, 11, 10): "8.1", date(2025, 11, 17): "8.2", date(2025, 11, 24): "8.3"}
    fill(path, value=lambda d: nov.get(d, "8"))
    _, (got, _) = bars(path)
    first = got[0]
    assert (first.month, first.count, first.previous, first.average) == (date(2025, 11, 1), 4, Decimal("8"), Decimal("8.15"))
    assert first.bps == Decimal("15.00") and got[1].bps == Decimal("-15.00")      # December back to 8.00


def test_a_month_is_grouped_by_value_date(tmp_path):
    path = tmp_path / "h.db"
    fill(path, value=lambda d: "9" if d == date(2026, 6, 1) else "8")   # Monday 1 June settles the auction of Thursday 28 May
    _, (got, _) = bars(path)
    june = next(b for b in got if b.month == date(2026, 6, 1))
    assert june.average > Decimal("8") and next(b for b in got if b.month == date(2026, 5, 1)).average == Decimal("8")


def test_a_month_with_no_point_stops_the_chart_and_is_named(tmp_path):
    path = tmp_path / "h.db"
    fill(path, skip=set(mondays(date(2026, 3, 2), date(2026, 3, 30))))
    _, (got, defects) = bars(path)
    assert got == () and len(defects) == 1 and defects[0].blocking
    assert "Mar 2026" in defects[0].message and defects[0].cells == ("2026-03-01",)


def test_the_month_before_the_first_bar_is_needed_too(tmp_path):
    path = tmp_path / "h.db"
    fill(path, first=date(2025, 11, 3))       # nothing in October 2025
    _, (got, defects) = bars(path)
    assert got == () and "Oct 2025" in defects[0].message


def test_an_empty_store_gives_no_bars_and_leaves_the_reason_to_the_reader(tmp_path):
    series, (got, defects) = bars(tmp_path / "h.db")
    assert got == () and defects == () and not series.drawn
