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
    fetch = lambda day: asked.append(day) or ROWS
    other = TODAY - timedelta(days=1)
    review_run.build_digital_payments_review(provider=FakeProvider(), today=TODAY, as_at=other, fetch_table=fetch)
    review_run.build_digital_payments_review(provider=FakeProvider(), today=TODAY, fetch_table=fetch)
    assert asked == [other, TODAY]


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


# ---------------------------------------------------------------------------
# The previous issue's average forward P/E, for the outlook's week-on-week comparison
# ---------------------------------------------------------------------------

from cytonn_weekly.weekly import previous_issue as pi

CLOSING = ("<p>The average forward P/E of the digital payment stocks tracked (AXP, Visa, Mastercard, Circle, "
           "Block, PayPal) was 24.5x (23.1x in #46).</p>")
HEADER_ROW = "<table><tr><th>Company</th><th>Forward P/E</th></tr><tr><td>Visa</td><td>27.5</td></tr></table>"


def _issue(body, slug="digital-payments", issue_id=893):
    issue = pi.Issue(issue_id, None)
    issue.sections[slug] = {"name": "Digital Payments", "body": body, "summary": ""}
    return issue


def test_the_prior_average_is_the_first_multiple_after_forward_pe_in_the_closing_sentence():
    assert review_run.prior_avg_pe_from(_issue(HEADER_ROW + "<p>Other news.</p>" + CLOSING)) == 24.5


def test_the_prior_average_is_none_when_nothing_can_be_read():
    assert review_run.prior_avg_pe_from(None) is None
    assert review_run.prior_avg_pe_from(_issue(CLOSING, slug="equities")) is None
    assert review_run.prior_avg_pe_from(_issue(HEADER_ROW + "<p>No multiple here.</p>")) is None
    assert review_run.prior_avg_pe_from(_issue("<p>The forward P/E was 900x.</p>")) is None


class _Spy(FakeProvider):
    def draft_outlook(self, table_stats, highlights, **context):
        self.context = context
        return super().draft_outlook(table_stats, highlights, **context)


def test_the_outlook_is_given_the_previous_issues_average():
    spy = _Spy()
    review = review_run.build_digital_payments_review(
        provider=spy, today=TODAY, fetch_table=lambda d: ROWS, previous_issue=lambda day: _issue(CLOSING))
    assert spy.context["prior_avg_pe"] == 24.5
    assert not any("previous week" in w or "Previous issue" in w for w in review.section["outlook"]["warnings"])


def test_an_unreadable_previous_issue_leaves_no_comparison_and_says_why():
    def down(day):
        raise pi.PreviousIssueError("cytonnreport.com is down")

    spy = _Spy()
    review = review_run.build_digital_payments_review(
        provider=spy, today=TODAY, fetch_table=lambda d: ROWS, previous_issue=down)
    warnings = review.section["outlook"]["warnings"]
    assert spy.context["prior_avg_pe"] is None
    assert any("no week-on-week comparison" in w for w in warnings)
    assert any("cytonnreport.com is down" in w for w in warnings)


def test_a_previous_issue_without_the_sentence_says_so():
    spy = _Spy()
    review = review_run.build_digital_payments_review(
        provider=spy, today=TODAY, fetch_table=lambda d: ROWS, previous_issue=lambda day: _issue("<p>Nothing.</p>"))
    assert spy.context["prior_avg_pe"] is None
    assert any("no average forward P/E sentence" in w for w in review.section["outlook"]["warnings"])
