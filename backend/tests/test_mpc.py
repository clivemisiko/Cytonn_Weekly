import json
from datetime import date
from pathlib import Path

import pytest

from cytonn_weekly.fixed_income import mpc
from cytonn_weekly.fixed_income import weekly as fiw
from cytonn_weekly.review.blocks import build_review, check_section, numbered

SOURCES = Path(__file__).parent / "fixtures" / "sources"
DEC_PDF = (SOURCES / "cbk_mpc_press_release_2026-12-09.pdf").read_bytes()
TEXTS = json.loads((SOURCES / "cbk_mpc_press_releases_captured_2026-12-14.json").read_text(encoding="utf-8"))["releases"]
DEC = "MPC-Press-Release-Meeting-of-December-9-2026.pdf"
UPLOADS = "https://centralbank.go.ke/wp-content/uploads/comm_12749/"
NONE = {"release": None, "previous": None, "unread": []}


@pytest.fixture
def cbk(monkeypatch):
    """CBK's media library holding every captured release; the December 2026 one is the real PDF, the rest their captured text."""
    real, asked = mpc._pdf_text, []
    monkeypatch.setattr(mpc, "_pdf_text", lambda data: real(data) if data.startswith(b"%PDF") else data.decode("utf-8"))

    def get(url):
        asked.append(url)
        if "wp-json" in url:
            assert "search=MPC+Press+Release" in url
            names = [DEC, *TEXTS, "MPC-Agricultural-Survey-July-2026-Final.pdf"]
            return json.dumps([{"source_url": UPLOADS + n} for n in names]).encode()
        name = url.rsplit("/", 1)[-1]
        return DEC_PDF if name == DEC else TEXTS[name].encode("utf-8")

    get.asked = asked
    return get


def week(friday, get):
    return mpc.fetch_decision(date.fromordinal(friday.toordinal() - 6), friday, get)


def test_every_captured_wording_of_the_decision_is_read():
    read = {r["meeting"].isoformat(): (r["decision"], r["previous_rate"], r["rate"]) for r in map(mpc.parse_release, TEXTS.values())}
    assert read == {
        "2026-10-07": ("hold", None, 8.75), "2026-08-11": ("hold", None, 8.75), "2026-06-09": ("hold", None, 8.75),
        "2026-04-08": ("hold", None, 8.75), "2026-02-10": ("cut", 9.0, 8.75), "2025-12-09": ("cut", 9.25, 9.0),
        "2025-06-10": ("cut", 10.0, 9.75), "2025-02-05": ("cut", 11.25, 10.75), "2024-12-05": ("cut", 12.0, 11.25),
        "2024-10-08": ("cut", None, 12.0), "2024-08-06": ("cut", None, 12.75), "2024-06-05": ("hold", None, 13.0),
        "2024-02-06": ("rise", 12.5, 13.0)}


@pytest.mark.parametrize("change,why", [
    (("maintain the Central Bank Rate (CBR) at", "keep the CBR at"), "0 decisions"),
    (("held on", "for"), "when the Committee met"),
    (("maintain the Central Bank Rate (CBR) at 8.75", "lower the Central Bank Rate (CBR) by 25 basis points to 8.75 percent from 9.50"),
     "do not agree"),
])
def test_a_release_whose_decision_is_unclear_is_refused_not_guessed(change, why):
    text = " ".join(mpc._pdf_text(DEC_PDF).split())
    assert change[0] in text
    with pytest.raises(ValueError, match=why):
        mpc.parse_release(text.replace(*change))


def test_the_december_2026_decision_is_worded_as_the_published_issue(cbk):
    """Cytonn Weekly #49.2026 (cytonnreport.com id 903) prints the first paragraph word for word."""
    problems = []
    block = fiw.mpc_block(week(date(2026, 12, 11), cbk), problems)
    decision, rest = block["body_md"].split("\n\n")
    assert block["title"] == "December 2026 Monetary Policy Committee (MPC) Meeting Highlight"
    assert decision == (
        "During the week, the Monetary Policy Committee (MPC) met on 9th December, 2026, to review the outcome of its previous policy "
        "decisions and decided to maintain the Central Bank Rate (CBR) at 8.75%, unchanged from the October 2026 meeting.")
    assert rest.startswith("The Committee concluded that the current monetary policy stance, with the Central Bank Rate unchanged at "
                           "8.75% remains appropriate")
    assert rest.endswith("The next MPC meeting is scheduled for February 2027.")
    assert block["sources"][0]["url"].endswith(DEC) and problems == []


@pytest.mark.parametrize("friday,says", [
    (date(2026, 2, 13), "lower the Central Bank Rate (CBR) by 25.0 bps to 8.75%, from 9.00% at the December 2025 meeting."),
    (date(2024, 10, 11), "lower the Central Bank Rate (CBR) by 75.0 bps to 12.00%, from 12.75% at the August 2024 meeting."),
    (date(2024, 2, 9), "raise the Central Bank Rate (CBR) by 50.0 bps to 13.00%, from 12.50% at the previous meeting."),
    (date(2026, 8, 14), "maintain the Central Bank Rate (CBR) at 8.75%, unchanged from the June 2026 meeting."),
])
def test_a_cut_a_rise_and_a_hold_name_the_rate_before_and_its_meeting(cbk, friday, says):
    assert fiw.mpc_block(week(friday, cbk), [])["body_md"].split("\n\n")[0].endswith(says)


def test_a_misnamed_file_is_placed_by_the_date_printed_inside_it(cbk):
    # CBK's "Meeting of June 9 2025" file is the release of 9 June 2026
    assert week(date(2026, 6, 12), cbk)["release"]["meeting"] == date(2026, 6, 9)
    assert week(date(2025, 6, 13), cbk)["release"]["meeting"] == date(2025, 6, 10)


def test_a_week_with_no_meeting_has_no_part_and_downloads_no_release(cbk):
    fetched = week(date(2026, 12, 4), cbk)
    assert fetched == NONE and len(cbk.asked) == 1
    assert fiw.mpc_block(fetched, []) is None and fiw.mpc_block(None, []) is None


def test_an_unreadable_release_of_the_week_is_a_named_missing_part(cbk):
    broken = lambda url: b"%PDF-broken" if url.endswith(DEC) else cbk(url)   # noqa: E731
    block = fiw.mpc_block(week(date(2026, 12, 11), broken), [])
    assert block["kind"] == "unavailable" and DEC in block["reason"]


def test_a_listing_with_no_release_at_all_is_an_error_not_a_quiet_week():
    with pytest.raises(LookupError, match="no MPC press release"):
        mpc.fetch_decision(date(2026, 12, 5), date(2026, 12, 11), lambda url: b"[]")


def _flagged(block):
    content = {"section": "fixed_income", "title": "Fixed Income", "blocks": numbered([block]), "warnings": []}
    return [i for i in build_review(content, check_section(content)).review_items if i.status == "flagged"]


def test_the_figures_check_clean_and_a_hold_at_another_rate_than_the_last_meeting_is_flagged(cbk):
    fetched = week(date(2026, 12, 11), cbk)
    assert _flagged(fiw.mpc_block(fetched, [])) == []
    assert _flagged(fiw.mpc_block(week(date(2026, 2, 13), cbk), [])) == []
    fetched["previous"]["rate"] = 9.0
    assert len(_flagged(fiw.mpc_block(fetched, []))) == 1


def test_the_summary_takes_only_the_decision_after_the_bond_paragraphs():
    def block(id_, kind, text):
        return {"id": id_, "kind": kind, "body_md": text}

    blocks = [block("tbills", "computed", "T-bills."), block("tbonds", "computed", "T-bonds."), block("bidding_range", "supplied", "Range."),
              block("inflation_projection", "supplied", "Projection."), block("mpc", "computed", "Decision.\n\nConclusion."),
              block("highlight_x", "narrative", "Story.")]
    assert fiw.compose_summary(blocks).split("\n\n") == ["T-bills.", "T-bonds.", "Range.", "Decision.", "Projection.", "Story."]
    blocks[4] = {"id": "mpc", "kind": "unavailable"}
    assert "Decision." not in fiw.compose_summary(blocks)
