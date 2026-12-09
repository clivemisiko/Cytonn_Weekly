import json
from datetime import date
from pathlib import Path

import pytest

from cytonn_weekly.fixed_income import cbk_auctions as cbk

SOURCES = Path(__file__).parent / "fixtures" / "sources"
CAPTURED = json.loads((SOURCES / "cbk_results_lists_captured_2026-12-08.json").read_text(encoding="utf-8"))
TBILL_PDF = (SOURCES / "cbk_tbill_2026-09-28.pdf").read_bytes()
TBOND_PDF = (SOURCES / "cbk_tbond_2026-09-21.pdf").read_bytes()

# The listing page as CBK serves it now: pdfs, but none of them a result.
LISTING = '<a href="https://centralbank.go.ke/wp-content/uploads/media/AuctionRules-Guidelines.pdf">rules</a>'


def results_page(post_id, nonce="n0nce123"):
    """The parts of CBK's results page the list is asked from: the body class, the inline settings and the post id."""
    return ('<body class="single-statistics postid-%s"><script>var StatisticsServerSide = '
            '{"ajaxUrl":"https://centralbank.go.ke/wp-admin/admin-ajax.php","nonce":"%s"};'
            'var post_id = %s;</script></body>') % (post_id, nonce, post_id)


def site(tbill_rows=None, tbond_rows=None):
    """A ``get`` and a ``post`` standing for CBK: the listing and results pages, and the list's admin-ajax answers."""
    asked, posted = [], []

    def get(url):
        asked.append(url)
        if url == cbk.TBILL_LISTING or url == cbk.TBOND_LISTING:
            return LISTING.encode()
        if url == cbk.TBILL_RESULTS_PAGE:
            return results_page(23480).encode()
        if url == cbk.TBOND_RESULTS_PAGE:
            return results_page(16337).encode()
        return b"%PDF-" + url.encode()

    def post(url, form):
        posted.append((url, dict(form)))
        rows = (tbill_rows if form["post_id"] == "23480" else tbond_rows) or []
        start, length = int(form["start"]), int(form["length"])
        return json.dumps({"draw": int(form["draw"]), "recordsTotal": len(rows), "recordsFiltered": len(rows),
                           "data": rows[start:start + length]}).encode()

    return get, post, asked, posted


def captured_site():
    get, post, asked, posted = site(CAPTURED["tbills"]["data"], CAPTURED["tbonds"]["data"])
    return get, post, asked, posted


def test_the_tbill_list_is_asked_the_way_the_results_page_does():
    get, post, asked, posted = captured_site()
    links = cbk.results_links(cbk.TBILL_LISTING, cbk.TBILL_RESULTS_PAGE, "91_day_historical_treasury_bill_results", get, post)
    assert [cbk.link_value_date(u) for u in links] == [date(2026, 12, 7), date(2026, 11, 30), date(2026, 11, 23), date(2026, 11, 16)]
    assert all(u.startswith("https://centralbank.go.ke/wp-content/uploads/statistics/") and u.endswith(".pdf") for u in links)
    assert asked == [cbk.TBILL_LISTING, cbk.TBILL_RESULTS_PAGE]
    (url, form), = posted
    assert url == cbk.AJAX_URL
    assert form == {"action": "statistics_datatable", "nonce": "n0nce123", "post_id": "23480", "field_names": "[]",
                    "stats_filters": "{}", "draw": "1", "start": "0", "length": "100"}


def test_the_tbond_list_names_its_switches_by_file_name():
    get, post, _, posted = captured_site()
    links = cbk.results_links(cbk.TBOND_LISTING, cbk.TBOND_RESULTS_PAGE, "historical_treasury_bond_results", get, post)
    assert [cbk.link_kind(u) for u in links[:5]] == ["primary", "switch", "primary", "primary", "switch"]
    assert cbk.link_value_date(links[0]) == date(2026, 11, 23) and posted[0][1]["post_id"] == "16337"


def test_hyphenated_file_names_carry_their_value_date():
    name = "https://centralbank.go.ke/wp-content/uploads/statistics/949987500_RESULTS-2711-091-2685-182-2641-364-DATED-07-12-2026.pdf"
    assert cbk.link_value_date(name) == date(2026, 12, 7)
    assert cbk.link_value_date("x/RESULTS DATED 28-09-2026.pdf") == date(2026, 9, 28)                       # the old spelling
    assert cbk.link_value_date("x/RESULTS DATED 21.09.2024.pdf") is None                                     # dotted only when asked
    assert cbk.link_value_date("x/RESULTS-DTD-21.09.2024.pdf", dotted=True) == date(2024, 9, 21)


def numbered_rows(count, newest=date(2026, 12, 7)):
    """``count`` weekly rows, newest first, in the shape CBK answers (a date and a download link)."""
    rows = []
    for n in range(count):
        day = date.fromordinal(newest.toordinal() - 7 * n)
        rows.append([day.strftime("%d/%m/%Y"), f'<a href="https://centralbank.go.ke/wp-content/uploads/statistics/{n}_RESULTS-DATED-{day:%d-%m-%Y}.pdf" '
                                               f'class="button" download>Download</a>'])
    return rows


def test_every_call_is_read_until_the_list_is_out_unless_a_start_day_stops_it():
    rows = numbered_rows(250)
    get, post, _, posted = site(tbill_rows=rows)
    everything = cbk.results_links(cbk.TBILL_LISTING, cbk.TBILL_RESULTS_PAGE, "x", get, post)
    assert len(everything) == 250 and [f["start"] for _, f in posted] == ["0", "100", "200"]
    # a start day the first call already reaches back past needs no second call; one older than its rows does
    get, post, _, posted = site(tbill_rows=rows)
    cbk.results_links(cbk.TBILL_LISTING, cbk.TBILL_RESULTS_PAGE, "x", get, post, since=date(2026, 12, 1))
    assert [f["start"] for _, f in posted] == ["0"]
    get, post, _, posted = site(tbill_rows=rows)
    cbk.results_links(cbk.TBILL_LISTING, cbk.TBILL_RESULTS_PAGE, "x", get, post, since=date(2020, 1, 1))
    assert len(posted) == 3


def test_a_page_in_the_old_layout_is_still_read_and_never_asked_over_the_wire():
    old = (SOURCES / "cbk_tbond_listing_excerpt.html").read_text(encoding="utf-8")
    posted = []
    links = cbk.results_links(cbk.TBOND_LISTING, cbk.TBOND_RESULTS_PAGE, "historical_treasury_bond_results",
                              lambda url: old.encode(), lambda url, form: posted.append(url) or b"")
    assert len(links) == 4 and posted == []


def test_a_page_or_answer_that_is_not_what_was_seen_is_said_not_read_as_empty():
    get, post, _, _ = site(numbered_rows(3))
    with pytest.raises(LookupError, match="does not print the list's nonce and post id"):
        cbk.results_links(cbk.TBILL_LISTING, cbk.TBILL_RESULTS_PAGE, "x", lambda url: LISTING.encode(), post)
    with pytest.raises(LookupError, match="refused the request"):
        cbk.results_links(cbk.TBILL_LISTING, cbk.TBILL_RESULTS_PAGE, "x", get,
                          lambda url, form: b'{"success":false,"data":{"message":"Invalid statistic."}}')
    with pytest.raises(LookupError, match="did not answer with JSON"):
        cbk.results_links(cbk.TBILL_LISTING, cbk.TBILL_RESULTS_PAGE, "x", get, lambda url, form: b"<html>blocked</html>")


def test_a_weeks_tbill_results_are_found_through_the_list_and_read():
    rows = [["28/09/2026", '<a href="https://centralbank.go.ke/wp-content/uploads/statistics/1_RESULTS-2700-091-2675-182-2630-364-DATED-28-09-2026.pdf" download>Download</a>']]
    get, post, asked, _ = site(tbill_rows=rows)
    base = get
    out = cbk.fetch_period_tbills(date(2026, 9, 21), date(2026, 10, 2), lambda url: TBILL_PDF if url.endswith(".pdf") else base(url), post=post)
    (auction,) = out["auctions"]
    assert auction["value_date"] == "2026-09-28" and auction["error"] is None and auction["rows"]
    assert out["listing_url"] == cbk.TBILL_LISTING


def test_a_weeks_tbond_results_skip_buybacks_and_read_the_rest():
    rows = [["x", '<a href="https://centralbank.go.ke/wp-content/uploads/statistics/2_RESULTS-FXD1-2019-020-AND-FXD1-2026-030-DATED-21-09-2026.pdf" download>Download</a>'],
            ["x", '<a href="https://centralbank.go.ke/wp-content/uploads/statistics/3_BUYBACK-RESULTS-DATED-22-09-2026.pdf" download>Download</a>']]
    get, post, _, _ = site(tbond_rows=rows)
    base = get
    out = cbk.fetch_period_tbonds(date(2026, 9, 14), date(2026, 9, 25), lambda url: TBOND_PDF if url.endswith(".pdf") else base(url), post=post)
    assert [a["value_date"] for a in out["auctions"]] == ["2026-09-21"] and out["auctions"][0]["error"] is None


def test_the_latest_tbond_result_is_the_newest_primary_one():
    get, post, _, posted = captured_site()
    base = get
    latest = cbk.fetch_latest_tbond_results(lambda url: TBOND_PDF if url.endswith(".pdf") else base(url), post)
    assert latest["source_url"].endswith("DATED-23-11-2026.pdf") and len(posted) == 1


def test_a_tbill_file_renamed_without_a_date_takes_its_value_date_from_its_row():
    media = "https://centralbank.go.ke/wp-content/uploads/media/"
    rows = [["14/09/2026", '<a href="https://centralbank.go.ke/wp-content/uploads/statistics/1_RESULTS-2699-091-2673-182-2628-364-DATED-14-09-2026.pdf">Download</a>'],
            ["07/09/2026", f'<a href="{media}0001_2698.pdf">Download</a>'],
            ["31/08/2026", f'<a href="{media}0002_2697.pdf">Download</a>']]
    get, post, _, _ = site(rows)
    got = cbk.fetch_period_tbills(date(2026, 8, 1), date(2026, 9, 30), get, post=post)
    assert [a["value_date"] for a in got["auctions"]] == ["2026-09-14", "2026-09-07", "2026-08-31"]
