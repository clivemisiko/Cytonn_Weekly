"""The T-bill subscription chart: the year bars read out of the store (charts/store_series.py ``yearly_averages``), the drawer
(charts/draw_groups.py) and the block and review items (charts/store_block.py).  Invented points only."""

import struct
from datetime import date, timedelta
from decimal import Decimal

import pytest

from cytonn_weekly.charts import draw_groups as dg
from cytonn_weekly.charts import store_block as sb
from cytonn_weekly.charts import store_series as ss
from cytonn_weekly.history import store

SPEC = ss.TBILL_SUBSCRIPTION
FRIDAY = date(2026, 11, 27)
TENORS = SPEC.subjects


def put(path, subject, day, value):
    store.record(path, key=SPEC.key, subject=subject, unit="pct", section="fixed_income", cadence="week", label="T-bill subscription",
                 as_of=day.isoformat(), week_ending=(day - timedelta(days=3)).isoformat(), value=value, origin="fetched",
                 source_kind="source", source_ref=f"https://x/{day}.pdf", confirmed_by=store.FETCHED)


def fill(path, first=date(2023, 1, 2), last=date(2026, 11, 30), skip=(), value=lambda subject, day: "100"):
    day = first
    while day <= last:
        if day not in skip:
            for t in TENORS:
                put(path, t, day, value(t, day))
        day += timedelta(days=7)


def groups(path):
    series = ss.read_store_series(path, SPEC, FRIDAY)
    return series, ss.yearly_averages(series)


def test_the_window_starts_on_the_first_of_january_three_years_back():
    assert ss.window_start(SPEC, FRIDAY) == date(2023, 1, 1)
    assert ss.window_start(SPEC, date(2027, 1, 8)) == date(2024, 1, 1)


def test_four_groups_the_last_being_the_year_so_far(tmp_path):
    path = tmp_path / "h.db"
    fill(path)
    _, (got, defects) = groups(path)
    assert [g.label for g in got] == ["2023", "2024", "2025", "2026 YTD"] and defects == ()
    assert [g.to_date for g in got] == [False, False, False, True]
    assert [s for s, _, _ in got[0].averages] == list(TENORS) and got[-1].averages[0][2] == 11     # January to November


def test_a_year_is_the_average_of_its_monthly_averages_not_of_its_weeks(tmp_path):
    path = tmp_path / "h.db"
    # 2025 January has four Mondays at 100 and the other months one Monday each at 200: weeks average above 100, months above too, but differently.
    def value(subject, day):
        return "100" if day.year != 2025 else ("100" if day.month == 1 else "200")
    fill(path, first=date(2023, 1, 2), last=date(2026, 11, 30), value=value)
    _, (got, _) = groups(path)
    year = next(g for g in got if g.year == 2025)
    assert year.averages[0][1] == (Decimal(100) + Decimal(200) * 11) / 12


def test_a_month_is_grouped_by_value_date(tmp_path):
    path = tmp_path / "h.db"
    fill(path, value=lambda s, d: "500" if d == date(2025, 6, 2) else "100")      # Monday 2 June belongs to June, not to May
    _, (got, _) = groups(path)
    june = next(g for g in got if g.year == 2025).averages[0][1]
    assert june > Decimal(100)


def test_a_missing_month_blocks_the_chart(tmp_path):
    path = tmp_path / "h.db"
    skip = {d for d in (date(2023, 1, 2) + timedelta(days=7 * n) for n in range(400)) if (d.year, d.month) == (2024, 10)}
    fill(path, skip=skip)
    series, (got, defects) = groups(path)
    assert got == () and any(d.blocking and "Oct 2024" in d.message and "2024 bar cannot be worked out" in d.message for d in defects)
    assert not sb.with_bars(series).drawn


def test_a_tenor_with_no_point_in_a_year_blocks_the_chart(tmp_path):
    path = tmp_path / "h.db"
    fill(path)
    other = tmp_path / "o.db"
    fill(other, first=date(2024, 1, 1))
    _, (got, defects) = groups(other)
    assert got == () and any("no point in 2023" in d.message and d.blocking for d in defects)


def test_the_axis_comes_out_of_the_bars_as_in_the_published_chart():
    assert dg.y_axis(540.7) == (750, 250)       # 0.0% to 750.0% in steps of 250
    top, step = dg.y_axis(80.0)
    assert top / step <= dg.MAX_INTERVALS and top >= 80 * 1.1 - step


def test_figures_are_printed_as_percentages_to_one_decimal_half_up():
    assert dg.label(Decimal("540.65")) == "540.7%" and dg.label(Decimal("29.05")) == "29.1%" and dg.label(Decimal("5")) == "5.0%"
    assert dg.tenor_name("91-day") == "91-day T bill"


def test_the_picture_has_a_bar_a_tenor_and_year_and_the_published_colours(tmp_path):
    path = tmp_path / "h.db"
    fill(path, value=lambda s, d: {"91-day": "400", "182-day": "100", "364-day": "150"}[s])
    series = sb.with_bars(ss.read_store_series(path, SPEC, FRIDAY))
    fig = dg.figure(series)
    ax = fig.axes[0]
    assert len(ax.patches) == 12
    colours = {tuple(round(c, 2) for c in p.get_facecolor()) for p in ax.patches}
    assert len(colours) == 3
    assert [t.get_text() for t in ax.get_xticklabels()] == ["2023", "2024", "2025", "2026 YTD"]
    assert struct.unpack(">8s", dg.render_png(series)[:8])[0] == b"\x89PNG\r\n\x1a\n"
    assert "2026 YTD 91-day 400.0%" in dg.alt_text(series)


def test_a_series_with_blocking_defects_is_never_drawn(tmp_path):
    path = tmp_path / "h.db"
    fill(path, first=date(2024, 1, 1))
    series = sb.with_bars(ss.read_store_series(path, SPEC, FRIDAY))
    with pytest.raises(ValueError):
        dg.figure(series)


def test_the_block_holds_the_groups_and_the_review_says_how_the_bars_are_worked_out(tmp_path):
    path = tmp_path / "h.db"
    fill(path)
    blocks, files = sb.store_chart_blocks(path, FRIDAY, specs=(SPEC,))
    b = blocks[0]
    assert b["status"] == "drawn" and b["chart_id"] == "tbill_subscription" and SPEC.id in files
    assert [g["label"] for g in b["groups"]] == ["2023", "2024", "2025", "2026 YTD"] and b["groups"][0]["bars"][0]["display"] == "100.0%"
    parts = sb.store_parts(b)
    text = " ".join(str(p.note) for p in parts)
    assert "average of the year's monthly averages" in text and "2026 YTD: 91-day 100.0%" in text


def test_a_blocked_block_is_not_drawn_and_says_why(tmp_path):
    path = tmp_path / "h.db"
    fill(path, first=date(2024, 1, 1))
    blocks, files = sb.store_chart_blocks(path, FRIDAY, specs=(SPEC,))
    assert blocks[0]["status"] == "not_drawn" and files == {} and blocks[0]["groups"] == []


def test_the_printed_rates_of_neighbouring_bars_never_overlap_even_when_the_bars_are_equal(tmp_path):
    path = tmp_path / "h.db"
    fill(path, value=lambda s, d: {"91-day": "400", "182-day": "109.7", "364-day": "106.3"}[s])     # the 2024 bars of the published chart
    fig = dg.figure(sb.with_bars(ss.read_store_series(path, SPEC, FRIDAY)))
    fig.canvas.draw()
    ax = fig.axes[0]
    boxes = sorted((t.get_window_extent() for t in ax.texts if (t.get_gid() or "").startswith("bar-label-")), key=lambda b: b.x0)
    assert len(boxes) == 12
    assert all(a.x1 <= b.x0 for a, b in zip(boxes, boxes[1:]) if abs(a.y0 - b.y0) < a.height)


def test_the_printed_rates_are_drawn_above_the_bars(tmp_path):
    path = tmp_path / "h.db"
    fill(path)
    ax = dg.figure(sb.with_bars(ss.read_store_series(path, SPEC, FRIDAY))).axes[0]
    labels = [t for t in ax.texts if (t.get_gid() or "").startswith("bar-label-")]
    assert labels and min(t.get_zorder() for t in labels) > max(p.get_zorder() for p in ax.patches)   # newer matplotlib hid them under the bars
