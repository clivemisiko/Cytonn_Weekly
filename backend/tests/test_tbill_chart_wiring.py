"""The T-bill yields chart in the Fixed Income draft: this week's results are added to the history store, then the chart is
drawn from it (build_fixed_income_review(tbill_chart=True)).  Invented points; the fetchers are stand-ins."""

from datetime import date

from cytonn_weekly.fixed_income import weekly as fiw
from cytonn_weekly.history import store, tbills
from cytonn_weekly.weekly import inputs as wi
from tests import weekly_helpers as wh
from tests.test_store_block import fill
from tests.test_tbill_results_fallback import RESULTS, WEEK, bulletin_without_91_day


def fetchers(results):
    down = lambda *a: (_ for _ in ()).throw(LookupError("not in this test"))   # noqa: E731
    return fiw.Fetchers(usd_rates=down, bulletin=down, tbonds=down, previous_issue=down, releases=down, tbill_results=results,
                        cpi=down, prospectuses=lambda start, end: {"listing_url": "", "prospectuses": [], "unread": []},
                        brent=lambda friday: None)


def build(tmp_path, monkeypatch, results, **kw):
    b = bulletin_without_91_day()
    monkeypatch.setattr(wi.WeeklyInputs, "bulletin", property(lambda self: b))
    monkeypatch.setattr(wi.WeeklyInputs, "matches", lambda self, name: True)
    return fiw.build_fixed_income_review(WEEK.ending, inputs=wi.WeeklyInputs(WEEK, tmp_path), fetchers=fetchers(results),
                                         draft=wh.no_draft, **kw)


def chart(review):
    return next(b for b in review.section["blocks"] if b.get("kind") == "chart")


def test_this_weeks_results_are_added_to_the_store_and_the_chart_is_drawn(tmp_path, monkeypatch):
    db = tmp_path / "history.db"
    fill(db, first=date(2025, 3, 31), last=date(2026, 9, 21))      # the store holds history up to the week before
    calls = []

    def results(start, end, folder):
        calls.append((start, end))
        return RESULTS

    review = build(tmp_path, monkeypatch, results, tbill_chart=True, history_db=db)
    assert len(calls) == 1                                            # the results the section already fetched are the ones stored
    got = store.current(db, tbills.YIELD, "91-day", since="2026-10-05")
    assert [(r["as_of"], r["value"]) for r in got] == [("2026-10-05", "7.8123")]
    b = chart(review)
    assert (b["status"], b["origin"], b["newest_date"]) == ("drawn", "store", "2026-10-05")
    assert set(getattr(review, "_chart_files")) == {"tbill_yields"}
    assert any(i.kind == "chart" and "where the plotted history comes from" in i.ref for i in review.review_items)


def test_an_empty_store_and_no_results_leave_the_chart_not_drawn_but_the_draft_is_built(tmp_path, monkeypatch):
    def down(start, end, folder):
        raise LookupError("CBK did not answer")

    review = build(tmp_path, monkeypatch, down, tbill_chart=True, history_db=tmp_path / "history.db")
    b = chart(review)
    assert b["status"] == "not_drawn" and getattr(review, "_chart_files") == {}
    assert any(i.kind == "chart" and i.status == "flagged" for i in review.review_items)


def test_without_the_flag_there_is_no_chart_and_the_store_is_left_alone(tmp_path, monkeypatch):
    db = tmp_path / "history.db"
    review = build(tmp_path, monkeypatch, lambda *a: RESULTS, history_db=db)
    assert not [b for b in review.section["blocks"] if b.get("kind") == "chart"]
    assert not db.exists()


def test_top_up_adds_each_point_once(tmp_path):
    db = tmp_path / "history.db"
    first = tbills.top_up(db, RESULTS["auctions"])
    again = tbills.top_up(db, RESULTS["auctions"])
    assert first["written"] == {"added": 6} and again["written"] == {"unchanged": 6}
    assert len(first["left_out"]) == 6          # the invented results carry no subscription figure
