import pytest
from review_helpers import LocalFakeProvider, make_review

from api import notify
from cytonn_weekly.digital_payments import summary as sm

from test_digital_payments_summary import read_docx


def _clean(review):
    for i in review.review_items:
        i.status = "clean"
    return review


def test_the_draft_follows_the_published_layout_and_needs_no_approval(tmp_path):
    review = make_review()
    assert review.decision != "approved"
    lines, tables = read_docx(sm.write_draft(review, tmp_path))
    assert "DRAFT: not yet reviewed or approved by the analyst. Check every figure and link before using it." in lines
    assert "Digital Payments Stock Performance" in lines
    assert any(t.startswith("The table below presents a snapshot of US-listed digital payments stocks, covering ") for t in lines)
    assert not any(t.startswith("I. ") or t == "Outlook" for t in lines)
    assert tables[0][0][1].startswith("Year Open 20")
    assert any("average P/E multiple" in t for t in lines)


def test_a_dev_mode_draft_is_refused(tmp_path):
    with pytest.raises(sm.SummaryNotAllowed):
        sm.write_draft(make_review(provider=LocalFakeProvider()), tmp_path)


def _send(review, slug, is_dev=False, tmp_path=None, monkeypatch=None):
    got = []
    monkeypatch.setattr(notify.auto_store, "section_recipients", lambda *a, **k: [{"name": "A", "email": "a@x.co"}])
    monkeypatch.setattr(sm, "SUMMARY_DIR", tmp_path)
    notify.notify_section_finished(None, section_slug=slug, section_title="Digital Payments", period="Week ending 2026-12-04",
                                   review=review, is_dev=is_dev,
                                   send_email=lambda to, subject, body, attachments=None: got.append(attachments) or True)
    return got


def test_the_ready_email_carries_the_draft_when_nothing_is_flagged(tmp_path, monkeypatch):
    review = _clean(make_review())
    got = _send(review, "digital_payments", tmp_path=tmp_path, monkeypatch=monkeypatch)
    assert got and got[0] and got[0][0].suffix == ".docx" and got[0][0].is_file()


def test_not_auto_verified_items_do_not_stop_the_attachment(tmp_path, monkeypatch):
    review = _clean(make_review())
    review.review_items[0].status = "not_auto_verified"
    assert _send(review, "digital_payments", tmp_path=tmp_path, monkeypatch=monkeypatch)[0]


def test_a_flagged_draft_is_attached_and_says_so(tmp_path, monkeypatch):
    flagged = make_review(tamper=True)
    ((path,),) = _send(flagged, "digital_payments", tmp_path=tmp_path, monkeypatch=monkeypatch)
    lines, _ = read_docx(path)
    assert any(t.startswith("DRAFT: not yet reviewed or approved") for t in lines)
    assert any(t.startswith(f"{flagged.flagged_count} flagged item") for t in lines)


def test_a_dev_draft_or_another_section_sends_no_attachment(tmp_path, monkeypatch):
    dev = make_review(provider=LocalFakeProvider())
    assert _send(dev, "digital_payments", is_dev=True, tmp_path=tmp_path, monkeypatch=monkeypatch) == [None]
    assert _send(_clean(make_review()), "equities", tmp_path=tmp_path, monkeypatch=monkeypatch) == [None]
