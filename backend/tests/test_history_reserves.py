"""CBK's reserves into the history store (history/reserves.py): the points, the first-printed rule and revisions, the week rule, and
the backfill against the committed bulletins.  No network: the listing is built here and the PDFs are the committed fixtures."""

import json
from datetime import date

from cytonn_weekly.history import reserves, store
from cytonn_weekly.weekly import cbk_bulletin
from tests import weekly_helpers as wh

FX = wh.FIXTURES


def bulletin(issued, rows, error=None):
    return {"issue_date": issued, "url": f"https://x/{issued}.pdf", "error": error,
            "reserves": [{"date": d, "usd_mn": u, "months": m} for d, u, m in rows]}


def test_a_thursday_belongs_to_the_friday_after_it():
    assert reserves.week_ending_of(date(2026, 10, 1)) == date(2026, 10, 2)
    assert reserves.week_ending_of(date(2026, 10, 2)) == date(2026, 10, 2)
    assert reserves.week_ending_of(date(2026, 10, 3)) == date(2026, 10, 9)


def test_points_hold_each_thursday_in_both_units_with_the_source():
    items, left_out, revisions = reserves.points([bulletin("2026-10-02", [(date(2026, 10, 1), 14930.0, 6.1)])])
    assert left_out == [] and revisions == [] and len(items) == 2
    mine = {i["key"]: i for i in items}
    usd = mine["fi.reserves.usd_mn"]
    assert (usd["value"], usd["unit"], usd["cadence"], usd["as_of"], usd["week_ending"]) == ("14930", "usd_mn", "week", "2026-10-01", "2026-10-02")
    assert (mine["fi.reserves.months"]["value"], mine["fi.reserves.months"]["unit"]) == ("6.1", "multiple")
    assert (usd["origin"], usd["source_ref"], usd["confirmed_by"]) == ("fetched", "https://x/2026-10-02.pdf", store.FETCHED)


def test_the_latest_bulletin_to_print_a_date_wins_and_each_change_is_a_revision():
    first = bulletin("2026-10-02", [(date(2026, 10, 1), 14930.0, 6.1)])
    later = bulletin("2026-10-09", [(date(2026, 10, 1), 14931.0, 6.1), (date(2026, 10, 8), 14900.0, 6.0)])
    items, _, revisions = reserves.points([later, first])          # given newest first: the order is the rule's, not the caller's
    usd = {i["as_of"]: i for i in items if i["key"] == "fi.reserves.usd_mn"}
    assert {d: i["value"] for d, i in usd.items()} == {"2026-10-01": "14931", "2026-10-08": "14900"}
    assert usd["2026-10-01"]["source_ref"] == "https://x/2026-10-09.pdf"        # the point names the bulletin whose figure it holds
    assert revisions == ["2026-10-01 usd_mn: 14930 replaced by 14931 printed in the bulletin of 2026-10-09"]


def test_an_implausible_import_cover_is_a_typo_and_is_not_used():
    first = bulletin("2024-10-04", [(date(2024, 9, 26), 7900.0, 4.1)])
    typo = bulletin("2024-10-18", [(date(2024, 9, 26), 7900.0, 41.0)])
    items, left_out, revisions = reserves.points([first, typo])
    assert {i["key"]: i["value"] for i in items}["fi.reserves.months"] == "4.1" and revisions == []
    assert any("41" in r and "not a plausible import cover" in r for r in left_out)


def test_an_older_bulletin_names_its_basis_in_the_source():
    old = bulletin("2025-03-14", [(date(2025, 3, 13), 10000.0, 5.1)])
    old["basis"] = "usable"
    items, _, _ = reserves.points([old])
    assert all(i["source_ref"] == "https://x/2025-03-14.pdf (usable reserves)" for i in items)
    plain = bulletin("2026-10-02", [(date(2026, 10, 1), 14930.0, 6.1)])
    plain["basis"] = "total"
    assert reserves.points([plain])[0][0]["source_ref"] == "https://x/2026-10-02.pdf"


def test_an_unreadable_bulletin_or_a_missing_figure_is_left_out_with_a_reason():
    items, left_out, _ = reserves.points([bulletin("2026-09-25", [], error="BulletinParseError: no Table 2"),
                                          bulletin("2026-10-02", [(date(2026, 10, 1), 14930.0, None)])])
    assert [i["key"] for i in items] == ["fi.reserves.usd_mn"]
    assert any("2026-09-25" in r and "no Table 2" in r for r in left_out) and any("no months" in r for r in left_out)


DOCS = "https://centralbank.go.ke/wp-content/uploads/documents"


def getter(files):
    """A fake ``get`` serving CBK's REST media library (one page of source_urls) and the committed PDFs."""
    urls = {f"{DOCS}/{name}.pdf": path for name, path in files.items()}

    def get(url):
        if url.startswith(cbk_bulletin.MEDIA_API):
            return json.dumps([{"source_url": u} for u in urls]).encode() if "page=1" in url else b"[]"
        return (FX / urls[url]).read_bytes()

    return get


FILES = {"Weekly CBK Bulletin, 2 October, 2026": "cbk_weekly_bulletin_2026-10-02.pdf",
         "Weekly CBK Bulletin, 13 November, 2026": "cbk_weekly_bulletin_2026-11-13.pdf"}


def test_backfill_reads_the_committed_bulletins_and_says_what_the_listing_holds():
    report = reserves.backfill(None, date(2026, 9, 1), date(2026, 11, 30), get=getter(FILES))
    assert (report["links"], report["listing_first"], report["listing_last"]) == (2, "2026-10-02", "2026-11-13")
    assert (report["bulletins"], report["readable"], report["first"], report["last"]) == (2, 2, "2026-09-03", "2026-11-12")
    assert report["points"] == {"fi.reserves.months": 10, "fi.reserves.usd_mn": 10} and report["written"] is None
    assert report["left_out"] == [] and report["revisions"] == []


def test_a_range_the_listing_does_not_reach_reads_nothing_and_the_report_shows_why():
    report = reserves.backfill(None, date(2024, 9, 1), date(2024, 12, 31), get=getter(FILES))
    assert report["bulletins"] == 0 and report["first"] is None and report["listing_first"] == "2026-10-02"


def test_apply_writes_each_point_once(tmp_path):
    db = tmp_path / "history.db"
    first = reserves.backfill(db, date(2026, 9, 1), date(2026, 11, 30), get=getter(FILES), apply=True)
    again = reserves.backfill(db, date(2026, 9, 1), date(2026, 11, 30), get=getter(FILES), apply=True)
    assert first["written"] == {"added": 20} and again["written"] == {"unchanged": 20}
    got = store.current(db, reserves.MONTHS, "")
    assert [r["value"] for r in got][:2] == ["6.1", "6.3"] and got[0]["as_of"] == "2026-09-03"
