"""Tests for review_run (the pipeline wiring) and two CoordinatorReview behaviours the review UI relies on.

These three tests used to live in the Streamlit screen's test file.  They never touched Streamlit, so
they stayed when that screen was retired: the wiring is what the API's Draft endpoint calls, and
accept_all_clean / claim context are what the web screen shows.  No network, no LLM.
"""

from review_helpers import ROWS, TODAY, FakeProvider, make_review

from cytonn_weekly.review import model as cr
from cytonn_weekly.digital_payments import review_run


def idx_of(review, fragment):
    (i,) = [n for n, it in enumerate(review.review_items) if fragment in it.ref]
    return i


def test_build_digital_payments_review_runs_the_pipeline_into_a_review():
    review = review_run.build_digital_payments_review(
        provider=FakeProvider(), today=TODAY, fetch_table=lambda today: ROWS,
    )
    assert isinstance(review, cr.CoordinatorReview)
    kinds = [i.kind for i in review.review_items]
    assert kinds.count(cr.TABLE_ROW) == 3 and kinds.count(cr.HIGHLIGHT_CLAIM) == 4
    # the checker compared formatted rows to the source rows: a faithful draft is all clean
    assert not review.by_status(cr.FLAGGED)
    assert {i.status for i in review.review_items if i.kind != cr.HIGHLIGHT_CLAIM} == {cr.CLEAN}
    assert review.section["week_end"] == TODAY.isoformat()


def test_the_table_is_fetched_as_at_the_given_day_and_otherwise_as_of_today():
    from datetime import timedelta

    asked = []
    fetch = lambda day, week_ago=None: asked.append((day, week_ago)) or ROWS
    other = TODAY - timedelta(days=1)
    review_run.build_digital_payments_review(provider=FakeProvider(), today=TODAY, as_at=other, fetch_table=fetch)
    review_run.build_digital_payments_review(provider=FakeProvider(), today=TODAY, fetch_table=fetch)
    assert asked == [(other, TODAY - timedelta(days=7)), (TODAY, None)]   # a closed Friday is still measured from the Friday before


def test_accept_all_clean_resolves_only_unresolved_clean_items():
    review = make_review(tamper=True)
    mine = review.review_items[idx_of(review, "Visa (V)")]
    mine.resolve(cr.FIX_NEEDED, "I disagree")

    n = review.accept_all_clean()

    clean = review.by_status(cr.CLEAN)
    assert n == len(clean) - 1
    assert all(i.resolution == cr.ACCEPT for i in clean if i is not mine)
    assert mine.resolution == cr.FIX_NEEDED and mine.resolution_note == "I disagree"  # not overwritten
    others = review.by_status(cr.FLAGGED) + review.by_status(cr.NOT_AUTO_VERIFIED)
    assert others and all(i.resolution is None for i in others)
    assert review.accept_all_clean() == 0


def test_claim_items_carry_their_source_for_hand_checking():
    review = make_review()
    claim = next(i for i in review.review_items if i.kind == cr.HIGHLIGHT_CLAIM)
    assert claim.context["url"].startswith("https://") and claim.context["cited_text"]
    assert next(i for i in review.review_items if i.kind == cr.TABLE_ROW).context == {}


def test_the_outlook_is_the_two_published_paragraphs_with_the_tables_average():
    review = review_run.build_digital_payments_review(provider=FakeProvider(), today=TODAY, fetch_table=lambda d: ROWS)
    outlook = review.section["outlook"]
    pe = f"{outlook['stats']['avg_forward_pe']:.1f}x"
    first, second = outlook["text"].split("\n\n")
    assert first.startswith(f"The stocks are currently trading at an average P/E multiple of {pe}, indicating that investors")
    assert second.startswith("We expect the global digital payments sector to continue shifting toward greater payment sovereignty")
    assert f"trading at an average forward P/E of {pe}, suggesting that much of the expected growth" in second
    assert outlook["drafted_by"].startswith("template:")
    assert any("carried from Cytonn Weekly #46.2026" in w for w in outlook["warnings"])
