"""The interbank rates chart: the points kept from Table 3 (history/interbank.py), the drawer (charts/draw_daily.py), the block, and
the weekly top-up.  Invented points only."""

import struct
from datetime import date, timedelta
from decimal import Decimal

import pytest

from cytonn_weekly.charts import draw_daily as dd
from cytonn_weekly.charts import store_block as sb
from cytonn_weekly.charts import store_series as ss
from cytonn_weekly.history import interbank, store

SPEC = ss.INTERBANK
FRIDAY = date(2026, 11, 27)


def bulletin(issued, rows, basis="interbank", error=None):
    return {"issue_date": issued, "url": f"https://x/{issued}.pdf", "basis": basis, "error": error,
            "interbank": [{"date": d, "deals": 10.0, "value_mn": 1000.0, "kesonia": r} for d, r in rows]}


def weekdays(first, last):
    day = first
    while day <= last:
        if day.weekday() < 5:
            yield day
        day += timedelta(days=1)


def fill(path, first=date(2022, 11, 1), last=date(2026, 11, 26), value=lambda d: "9.5", skip=()):
    items = [{"key": SPEC.key, "subject": "", "unit": "pct", "section": "fixed_income", "cadence": "day", "label": "Interbank rate",
              "as_of": day.isoformat(), "week_ending": interbank.week_ending_of(day).isoformat(), "value": value(day), "origin": "fetched",
              "source_kind": "source", "source_ref": f"https://x/{day}.pdf", "confirmed_by": store.FETCHED}
             for day in weekdays(first, last) if day not in skip]
    store.record_many(path, items)


def test_a_day_belongs_to_the_friday_on_or_after_it():
    assert interbank.week_ending_of(date(2026, 11, 23)) == date(2026, 11, 27)
    assert interbank.week_ending_of(date(2026, 11, 27)) == date(2026, 11, 27)


def test_points_hold_each_day_with_its_source_and_the_latest_bulletin_wins():
    first = bulletin("2026-10-02", [(date(2026, 10, 1), 8.75)])
    later = bulletin("2026-10-09", [(date(2026, 10, 1), 8.76), (date(2026, 10, 8), 8.7)])
    items, left_out, revisions = interbank.points([later, first])
    got = {i["as_of"]: i for i in items}
    assert {d: i["value"] for d, i in got.items()} == {"2026-10-01": "8.76", "2026-10-08": "8.7"} and left_out == []
    assert got["2026-10-01"]["source_ref"] == "https://x/2026-10-09.pdf" and got["2026-10-01"]["cadence"] == "day"
    assert revisions == ["2026-10-01: 8.75 replaced by 8.76 printed in the bulletin of 2026-10-09"]


def test_a_kesonia_bulletin_names_its_basis_in_the_source():
    items, _, _ = interbank.points([bulletin("2025-11-28", [(date(2025, 11, 27), 9.2)], basis="kesonia")])
    assert items[0]["source_ref"] == "https://x/2025-11-28.pdf (kesonia)"
    plain, _, _ = interbank.points([bulletin("2024-11-29", [(date(2024, 11, 28), 12.1)])])
    assert plain[0]["source_ref"] == "https://x/2024-11-29.pdf"


def test_an_implausible_rate_or_an_unreadable_bulletin_is_left_out_with_a_reason():
    items, left_out, _ = interbank.points([bulletin("2026-10-02", [(date(2026, 10, 1), 87.5), (date(2026, 10, 2), 8.7)]),
                                           bulletin("2026-09-25", [], error="BulletinParseError: no Table 3")])
    assert [i["as_of"] for i in items] == ["2026-10-02"]
    assert any("87.5" in r and "not a plausible" in r for r in left_out) and any("2026-09-25" in r and "no Table 3" in r for r in left_out)


def test_the_top_up_adds_new_days_and_never_replaces_a_stored_one(tmp_path):
    path = tmp_path / "h.db"
    one = interbank.top_up(path, [bulletin("2026-10-02", [(date(2026, 10, 1), 8.75)])])
    assert one["written"] == {store.ADDED: 1}
    two = interbank.top_up(path, [bulletin("2026-10-09", [(date(2026, 10, 1), 8.99), (date(2026, 10, 8), 8.7)])])
    assert two["written"] == {store.ADDED: 1, store.UNCHANGED: 1}
    assert [p["value"] for p in store.current(path, interbank.RATE, "")] == ["8.75", "8.7"]


def test_the_window_is_four_years_and_the_axis_comes_out_of_the_line():
    assert ss.window_start(SPEC, FRIDAY) == date(2022, 11, 1)
    assert dd.y_axis(17.4) == (25, 5)         # published: 0.0% to 25.0% over a highest point of about 17.4%
    assert dd.y_axis(9.0) == (15, 5)


def test_a_tick_every_second_month_from_the_window_start(tmp_path):
    series = ss.StoreSeries(SPEC, FRIDAY, (ss.StoreLine("Interbank rate", ()),), ())
    marks = dd.ticks(series)
    assert marks[:3] == [date(2022, 11, 1), date(2023, 1, 1), date(2023, 3, 1)] and marks[-1] == date(2026, 11, 1)


def test_the_picture_is_one_line_with_the_end_label_and_no_legend(tmp_path):
    path = tmp_path / "h.db"
    fill(path, value=lambda d: "8.75" if d.year == 2026 else "11.0")
    series = ss.read_store_series(path, SPEC, FRIDAY)
    assert series.drawn
    fig = dd.figure(series)
    ax = fig.axes[0]
    assert len(ax.lines) == 1 and fig.legends == []
    assert [t.get_text() for t in ax.get_yticklabels()][:2] == ["0.0%", "5.0%"]
    assert [t.get_text() for t in ax.get_xticklabels()][0] == "Nov 22" and [t.get_text() for t in ax.get_xticklabels()][-1] == "Nov 26"
    assert [a.get_text() for a in ax.texts if a.get_gid() == "end-label"] == ["8.8%"]       # 8.75 half up
    assert struct.unpack(">8s", dd.render_png(series)[:8])[0] == b"\x89PNG\r\n\x1a\n"
    assert "latest is 8.8%" in dd.alt_text(series)


def test_a_stale_or_empty_series_is_never_drawn(tmp_path):
    path = tmp_path / "h.db"
    fill(path, last=date(2026, 11, 10))
    series = ss.read_store_series(path, SPEC, FRIDAY)
    assert not series.drawn and any(d.kind == "stale" for d in series.defects)
    with pytest.raises(ValueError):
        dd.figure(series)


def test_the_block_is_a_store_chart_naming_the_bulletin_as_its_source(tmp_path):
    path = tmp_path / "h.db"
    fill(path)
    blocks, files = sb.store_chart_blocks(path, FRIDAY, specs=(SPEC,))
    b = blocks[0]
    assert b["status"] == "drawn" and b["chart_id"] == "interbank" and "interbank" in files
    assert b["source"]["name"] == "CBK weekly bulletin, Table 3 (history store)"
    assert b["lines"][0]["latest"]["display"] == "9.50%"
