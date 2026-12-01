"""CBK's T-bill results into the history store (history/tbills.py): the points, the week rule, the dotted 2024 file names,
and the backfill's dry run and write.  No network: the listing and PDFs are the committed fixtures."""

import json
from datetime import date

import pytest

from cytonn_weekly.fixed_income import cbk_auctions
from cytonn_weekly.history import store, tbills
from tests import weekly_helpers as wh

FX = wh.FIXTURES
CAPTURED = json.loads((FX / "cbk_tbill_q3_2025_q3_2026_captured_2026-10-06.json").read_text("utf-8"))


def auction(day="2026-10-05", error=None, **rows):
    base = {"91-day": (9.0, 150.0), "182-day": (8.9, 120.0), "364-day": (8.8, 310.5)}
    base.update(rows)
    return {"value_date": day, "url": f"https://x/{day}.pdf", "error": error,
            "rows": [{"tenor": t, "avg_rate_pct": a, "subscription_pct": s} for t, (a, s) in base.items()]}


def test_an_auction_belongs_to_the_report_week_whose_value_date_window_holds_it():
    assert tbills.week_ending_of(date(2026, 10, 5)) == date(2026, 10, 2)    # Monday: the Friday before
    assert tbills.week_ending_of(date(2026, 10, 3)) == date(2026, 10, 2)    # Saturday: the day after the Friday
    assert tbills.week_ending_of(date(2026, 10, 9)) == date(2026, 10, 2)    # Friday: the Friday a week before
    assert tbills.week_ending_of(date(2026, 10, 10)) == date(2026, 10, 9)


def test_points_hold_each_tenor_yield_and_subscription_with_the_source():
    items, left_out = tbills.points([auction()])
    assert left_out == [] and len(items) == 6
    mine = {(i["key"], i["subject"]): i for i in items}
    one = mine[("fi.tbill.yield", "91-day")]
    assert (one["value"], one["unit"], one["cadence"], one["as_of"], one["week_ending"]) == ("9", "pct", "week", "2026-10-05", "2026-10-02")
    assert (one["origin"], one["source_ref"], one["confirmed_by"]) == ("fetched", "https://x/2026-10-05.pdf", store.FETCHED)
    assert mine[("fi.tbill.subscription", "364-day")]["value"] == "310.5"


def test_an_unreadable_file_or_a_missing_figure_is_left_out_with_a_reason_and_nothing_else_is():
    items, left_out = tbills.points([auction("2026-09-28", error="BadPdf: x"), auction("2026-10-05", **{"182-day": (None, 120.0)})])
    assert len(items) == 5 and not any(i["as_of"] == "2026-09-28" for i in items)
    assert any("2026-09-28" in r and "could not be read" in r for r in left_out)
    assert any("2026-10-05 182-day" in r and "avg_rate_pct" in r for r in left_out)


def test_the_captured_results_make_ninety_yield_points():
    items, left_out = tbills.points(CAPTURED["auctions"])
    yields = [i for i in items if i["key"] == "fi.tbill.yield"]
    assert len(CAPTURED["auctions"]) == 30 and len(yields) == 90
    assert {i["subject"] for i in yields} == set(cbk_auctions.TENORS)
    assert len({(i["subject"], i["as_of"]) for i in yields}) == 90


def listing(*names):
    links = "".join(f'<a href="/uploads/91_day_historical_treasury_bill_results/{n}.pdf">r</a>' for n in names)
    return f"<html>{links}</html>".encode()


NEW = "1_RESULTS DATED 28-09-2026"
OLD = "2_RESULTS DATED 30.09.2024"          # 2024 files write the date with dots
PDF = (FX / "cbk_tbill_2026-09-28.pdf").read_bytes()


def getter(url):
    return listing(NEW, OLD) if url == cbk_auctions.TBILL_LISTING else PDF


def test_a_dotted_file_name_is_read_only_when_asked():
    assert cbk_auctions.link_value_date(f"x/{OLD}.pdf") is None
    assert cbk_auctions.link_value_date(f"x/{OLD}.pdf", dotted=True) == date(2024, 9, 30)
    assert cbk_auctions.link_value_date(f"x/{NEW}.pdf") == date(2026, 9, 28)
    plain = cbk_auctions.fetch_period_tbills(date(2024, 9, 1), date(2026, 12, 1), get=getter)
    assert [a["value_date"] for a in plain["auctions"]] == ["2026-09-28"]


def test_the_backfill_dry_run_counts_and_writes_nothing_then_apply_adds_and_is_repeatable(tmp_path):
    path = tmp_path / "history.db"
    dry = tbills.backfill(path, date(2024, 9, 1), date(2026, 12, 1), get=getter)
    assert (dry["auctions"], dry["readable"], dry["first"], dry["last"]) == (2, 2, "2024-09-30", "2026-09-28")
    assert dry["written"] is None and dry["points"]["fi.tbill.yield"] == 6
    assert store.current(path, "fi.tbill.yield", "91-day", confirmed_only=False) == []

    done = tbills.backfill(path, date(2024, 9, 1), date(2026, 12, 1), get=getter, apply=True)
    assert done["written"] == {store.ADDED: sum(dry["points"].values())}
    got = store.current(path, "fi.tbill.yield", "91-day")
    assert [p["as_of"] for p in got] == ["2024-09-30", "2026-09-28"] and got[0]["confirmed_by"] == store.FETCHED

    again = tbills.backfill(path, date(2024, 9, 1), date(2026, 12, 1), get=getter, apply=True)
    assert again["written"] == {store.UNCHANGED: sum(dry["points"].values())}


def test_a_figure_an_analyst_typed_is_never_replaced_by_a_fetched_one(tmp_path):
    path = tmp_path / "history.db"
    unit, cadence, section, label, _ = tbills.CATALOG["fi.tbill.yield"]
    store.record(path, key="fi.tbill.yield", subject="91-day", unit=unit, section=section, cadence=cadence, label=label,
                 as_of="2026-09-28", week_ending="2026-09-25", value="1.5", origin="typed", source_kind="form_field",
                 source_ref="invented", confirmed_by=store.FORM)
    tbills.backfill(path, date(2026, 9, 1), date(2026, 12, 1), get=getter, apply=True)
    (p,) = [p for p in store.current(path, "fi.tbill.yield", "91-day") if p["as_of"] == "2026-09-28"]
    assert p["value"] == "1.5" and p["confirmed_by"] == store.FORM
