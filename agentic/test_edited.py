import io
import sqlite3
import sys
from email.message import EmailMessage
from email.utils import format_datetime
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from docx import Document
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls

import edited
from test_server import client, friday  # noqa: F401 - client is a fixture

SECTIONS = ["fixed_income", "equities", "real_estate", "digital_payments", "focus"]
TEXT = ["Fixed Income", "The 91-day yield rose to 8.8% from 8.7%.", "Interbank rates were stable.", "Outlook: rates should hold."]


def word(paras, rows=(("Bond", "Yield"), ("FXD1", "12.6")), inserted=""):
    doc = Document()
    for t in paras:
        doc.add_paragraph(t)
    if rows:
        table = doc.add_table(0, 2)
        for r in rows:
            for cell, t in zip(table.add_row().cells, r):
                cell.text = t
    if inserted:
        p = doc.paragraphs[1]._p
        p.append(parse_xml(f'<w:ins {nsdecls("w")} w:id="1" w:author="A"><w:r><w:t xml:space="preserve">{inserted}</w:t></w:r></w:ins>'))
        p.append(parse_xml(f'<w:del {nsdecls("w")} w:id="2" w:author="A"><w:r><w:delText>gone</w:delText></w:r></w:del>'))
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def diff(a, b):
    return edited.changes(edited.lines(a), edited.lines(b))


def test_a_file_saved_unchanged_has_no_corrections_even_with_words_own_quotes():
    assert diff(word(TEXT + ['It\'s "firm".']), word(TEXT + ["It\u2019s \u201cfirm\u201d."])) == []


def test_every_kind_of_change_is_listed_once_in_order():
    new = [TEXT[0], "The 91-day yield rose to 8.9% from 8.7%.", TEXT[3], "A wholly new closing sentence for the team."]
    got = diff(word(TEXT), word(new, rows=(("Bond", "Yield"), ("FXD1", "12.8"))))
    assert [c["kind"] for c in got] == ["changed", "removed", "added", "changed"]
    assert edited.counts(got) == {"changed": 2, "added": 1, "removed": 1, "moved": 0, "figures": 2}
    assert got[0]["before"].endswith("8.8% from 8.7%.") and got[-1]["after"] == "FXD1 | 12.8"


def test_a_line_moved_is_one_change_not_two():
    assert [c["kind"] for c in diff(word(TEXT), word([TEXT[0], TEXT[2], TEXT[1], TEXT[3]]))] == ["moved"]


def test_tracked_changes_count_as_accepted():
    got = diff(word(TEXT), word(TEXT, inserted=" Bids were strong."))
    assert [c["after"] for c in got] == [TEXT[1] + " Bids were strong."]


@pytest.mark.parametrize("data", [b"", b"not a word file", b"\xd0\xcf\x11\xe0 old .doc", b"PK\x03\x04broken"])
def test_what_is_not_a_word_file_is_refused(data):
    with pytest.raises(edited.NotWord):
        edited.lines(data)


def test_a_file_that_unpacks_too_large_is_refused(monkeypatch):
    monkeypatch.setattr(edited, "MAX_UNPACKED", 100)
    with pytest.raises(edited.NotWord):
        edited.lines(word(TEXT))


def rewrite(data, old, new, unmark=False):
    """What an analyst does in Word: change a line, save.  ``unmark`` is a file rebuilt in another program."""
    doc = Document(io.BytesIO(data))
    for p in doc.paragraphs:
        if old in p.text:
            p.text = p.text.replace(old, new)
    if unmark:
        doc.core_properties.keywords = ""
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


class Inbox:
    """The team's mailbox."""
    def __init__(self):
        self.mail = {}

    def send(self, name, data, sender="Ann Analyst <ann@example.com>", hours_ago=0.0):
        msg = EmailMessage()
        n = len(self.mail) + 1
        msg["From"], msg["To"], msg["Subject"], msg["Message-ID"] = sender, "team@example.com", "For review", f"<m{n}@example.com>"
        msg["Date"] = format_datetime(datetime.now(timezone.utc) - timedelta(hours=hours_ago))
        msg.set_content("Attached.")
        msg.add_attachment(data, maintype="application", subtype="octet-stream", filename=name)
        self.mail[str(n).encode()] = msg.as_bytes()

    def login(self, *a): return "OK", []
    def select(self, *a, **k): return "OK", [b"1"]
    def search(self, *a): return "OK", [b" ".join(self.mail)]
    def fetch(self, num, query): return "OK", [(b"1", self.mail[num])]
    def logout(self): return "BYE", []


@pytest.fixture()
def desk(client, monkeypatch, tmp_path):
    """A week with a draft of any section, and a mailbox."""
    server, c = client
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend" / "tests"))
    from review_helpers import make_review

    week, box = friday(), Inbox()
    monkeypatch.setenv("CYTONN_INGEST_EMAIL", "team@example.com")
    monkeypatch.setenv("CYTONN_INGEST_PASSWORD", "x")
    monkeypatch.setenv("CYTONN_INGEST_ALLOWED_SENDERS", "@example.com")
    monkeypatch.setattr(server.inbox_ingest.imaplib, "IMAP4_SSL", lambda *a, **k: box)
    text = {s: [f"{s} opening line number {i}, about {s} and nothing else." for i in range(6)] + ["The rate was 8.8%."] for s in SECTIONS}

    def write(db, period, out, section=None, **_):
        path = tmp_path / f"{section or 'all'}.docx"
        path.write_bytes(word(text[section] if section else sum(text.values(), [])))
        return path

    monkeypatch.setattr(server.weekly_export, "write_weekly_report", write)

    def draft(section):
        review = make_review()
        review.section["section"] = section
        review.report_type, review.period = "weekly", server.period_of(server.week_of(week))
        server.review_store.save_review(review, section=section, db_path=server.DB)
        return review.run_id

    def look():
        server._LOOKED.clear()
        assert c.get(f"/api/inbox/{week}").json() == {"looked": True}

    return SimpleNamespace(server=server, c=c, week=week, box=box, draft=draft, look=look, text=text,
                           get=lambda s, q="": c.get(f"/api/download/{week}/{s}{q}"),
                           last=lambda s: c.get(f"/api/last/{week}/{s}").json()["result"],
                           listed=lambda s: next(x["file"] for x in c.get(f"/api/plan/{week}").json()["sections"] if x["slug"] == s),
                           approve=lambda s, run: c.post(f"/api/review/{week}/{s}/decide", json={"run_id": run, "decision": "approved", "flagged": 0}))


@pytest.mark.parametrize("section", SECTIONS)
def test_an_edited_draft_emailed_to_the_team_becomes_the_section_s_version(desk, section):
    run = desk.draft(section)
    assert desk.listed(section) == "drafted"
    got = desk.get(section)
    assert got.headers["x-not-approved"] and desk.last(section)["handed"] == "downloaded"
    assert desk.last(section)["decision"] is None and desk.listed(section) == "downloaded, not approved"

    v1, v2 = rewrite(got.content, "8.8%", "8.9%"), rewrite(got.content, "8.8%", "9.1%")
    desk.box.send("copy.docx", got.content)                        # the draft going round, nothing changed
    desk.look()
    assert desk.last(section)["final"] is None
    desk.box.send("Final v3.docx", v2, "Ben <ben@example.com>")
    desk.box.send("v1.docx", v1, hours_ago=1)                      # sent earlier, read later: the newest sent stands
    desk.look()
    now = desk.last(section)
    assert now["decision"] is None and desk.listed(section) == "edited version in"   # an email is not an approval
    assert (now["final"]["who"], now["final"]["name"], now["final"]["how"]) == ("Ben", "Final v3.docx", "emailed")
    assert [(x["kind"], x["figures"]) for x in now["final"]["changes"]] == [("changed", True)]
    assert desk.get(section).content == v2 and desk.get(section, "?draft=true").content == got.content

    assert desk.approve(section, run).status_code == 200           # approves the version that is in, and does not put the draft back
    assert desk.get(section).content == v2 and desk.listed(section) == "edited version, approved"
    rows = desk.c.get("/api/corrections.csv").text.splitlines()
    assert len(rows) == 2 and f"{desk.week},{section},\"edited file, emailed\",Ben,1,1,0,0,0,1,0" in rows[1]
    assert "Emailed an edited version" in [e["action"] for e in desk.c.get("/api/activity").json()["entries"]]


@pytest.mark.parametrize("section", SECTIONS)
def test_approve_as_is_keeps_the_draft_and_counts_no_correction(desk, section):
    run = desk.draft(section)
    first = desk.get(section).content
    assert desk.approve(section, run).status_code == 200
    now = desk.last(section)
    assert (now["decision"], now["handed"], now["final"], desk.listed(section)) == ("approved", "", None, "approved")
    assert "approved as is,,0" in desk.c.get("/api/corrections.csv").text
    desk.box.send("late.docx", rewrite(first, "8.8%", "8.7%"))     # a version sent after the approval still replaces it, in the open
    desk.look()
    assert desk.last(section)["final"]["name"] == "late.docx"


@pytest.mark.parametrize("section", SECTIONS)
def test_a_file_rebuilt_without_the_mark_is_known_by_its_text(desk, section):
    for s in SECTIONS:
        desk.draft(s)
        got = desk.get(s).content
        if s == section:
            mine = rewrite(got, "8.8%", "8.5%", unmark=True)
    desk.box.send("x.docx", mine)
    desk.look()
    assert [s for s in SECTIONS if desk.last(s)["final"]] == [section]


@pytest.mark.parametrize("what", ["another Word file", "the whole report", "a sender not on the list", "a broken file", "a draft of another copy of the app"])
def test_emailed_word_files_that_are_left_alone(desk, what, monkeypatch):
    for s in SECTIONS:
        desk.draft(s)
        got = desk.get(s).content
    edited_one = rewrite(got, "8.8%", "8.5%")
    sender = "Ann <ann@example.com>"
    if what == "another Word file":
        data = word(["Minutes of Monday's meeting."])
    elif what == "the whole report":
        data = rewrite(desk.get("all").content, "8.8%", "8.5%")
    elif what == "a broken file":
        data = b"PK\x03\x04 not really"
    elif what == "a sender not on the list":
        data, sender = edited_one, "X <x@elsewhere.test>"
    else:
        doc = Document(io.BytesIO(edited_one))
        doc.core_properties.keywords = "cytonn-weekly-draft-" + "0" * 32
        out = io.BytesIO()
        doc.save(out)
        data = out.getvalue()
    desk.box.send("a.docx", data, sender)
    desk.look()
    assert [s for s in SECTIONS if desk.last(s)["final"]] == []


def test_without_a_sender_list_no_email_can_change_a_section(desk, monkeypatch):
    desk.draft("equities")
    got = desk.get("equities").content
    monkeypatch.setenv("CYTONN_INGEST_ALLOWED_SENDERS", "")
    desk.box.send("a.docx", rewrite(got, "8.8%", "8.5%"))
    assert desk.c.get(f"/api/inbox/{desk.week}").json() == {"looked": False}
    desk.server.inbox_ingest.ingest_week(desk.server.week_of(desk.week), inputs_root=desk.server.ROOT, on_word=desk.server.word_from_mail)
    assert desk.last("equities")["final"] is None


def test_a_file_that_could_not_be_kept_is_read_again_next_time(desk, monkeypatch):
    desk.draft("equities")
    desk.box.send("a.docx", rewrite(desk.get("equities").content, "8.8%", "8.5%"))
    keep = desk.server.keep_edited
    monkeypatch.setattr(desk.server, "keep_edited", lambda *a, **k: 1 / 0)
    desk.look()
    monkeypatch.setattr(desk.server, "keep_edited", keep)
    desk.look()
    assert desk.last("equities")["final"]["name"] == "a.docx"


@pytest.mark.parametrize("section", SECTIONS)
def test_uploading_is_the_fallback_and_approves(desk, section):
    url = f"/api/final/{desk.week}/{section}?filename=mine.docx"
    assert desk.c.post(url, content=b"x").status_code == 409       # no draft yet
    desk.draft(section)
    got = desk.get(section).content
    assert desk.c.post(url, content=b"x").status_code == 422
    same = desk.c.post(url, content=got)
    assert same.status_code == 409 and "nothing changed" in same.text
    other = word(["Something else entirely."], rows=())
    assert desk.c.post(url, content=other).status_code == 409 and desk.last(section)["decision"] is None
    mine = rewrite(got, "8.8%", "8.5%")
    done = desk.c.post(url, content=mine).json()["result"]
    assert (done["decision"], done["final"]["how"], done["final"]["counts"]["figures"]) == ("approved", "uploaded", 1)
    assert desk.get(section).content == mine
    assert desk.c.post(url + "&sure=true", content=other).status_code == 200   # and it can be replaced, by one they are sure of
    assert desk.get(section).content == other


def test_the_whole_report_says_which_sections_have_an_edited_version(desk):
    for s in SECTIONS:
        desk.draft(s)
        got = desk.get(s).content
    assert desk.get("all").headers["x-edited-sections"] == ""
    desk.box.send("f.docx", rewrite(got, "8.8%", "8.5%"))
    desk.look()
    assert desk.get("all").headers["x-edited-sections"] == "focus"


def test_a_redraft_starts_over(tmp_path):
    path = tmp_path / "d.docx"
    path.write_bytes(word(TEXT))
    edited.hand_out(tmp_path, "focus", "2026-12-18", path)
    data = rewrite(path.read_bytes(), "stable", "volatile")
    ago = datetime.now(timezone.utc) - timedelta(hours=1)
    assert edited.keep_final(tmp_path, "focus", "2026-12-18", "emailed", "Ann", "a.docx", data, path.read_bytes(), [], ago)
    assert not edited.keep_final(tmp_path, "focus", "2026-12-18", "emailed", "Ann", "a.docx", data, path.read_bytes(), [])   # the same file again
    assert edited.state(tmp_path, "focus", "2026-12-18")["final"]
    edited.keep_final(tmp_path, "focus", "2026-12-18", "redrafted", "Ann")
    assert edited.state(tmp_path, "focus", "2026-12-18")["final"] is None


@pytest.mark.parametrize("section", SECTIONS)
def test_one_reminder_and_only_when_nothing_was_settled(desk, section, monkeypatch):
    import auto

    monkeypatch.setattr(auto.accounts, "users_db", lambda: desk.server.DB)
    monkeypatch.setattr("api.notify.auto_store.list_users_for_notification", lambda db: [{"email": "ann@example.com", "name": "Ann"}])
    monkeypatch.setattr("api.notify.auto_store.section_recipients", lambda s, db: [{"email": "ann@example.com", "name": "Ann"}])
    out = []
    send = lambda to, subject, body, **k: out.append((to, subject, body)) or True
    run = desk.draft(section)
    desk.get(section), desk.get(section)
    auto.remind(desk.server, send)
    assert out == []                                              # too soon
    monkeypatch.setattr(auto, "REMIND_AFTER_HOURS", 0)
    auto.remind(desk.server, send)
    desk.get(section)
    auto.remind(desk.server, send)
    assert len(out) == 1 and out[0][0] == ["ann@example.com"] and "Approve as is" in out[0][2] and "as usual" in out[0][2]

    with sqlite3.connect(desk.server.DATA / "history.db") as con:
        con.execute("UPDATE handed SET reminded = NULL")
    assert desk.approve(section, run).status_code == 200
    auto.remind(desk.server, send)
    assert len(out) == 1


def test_the_emailed_digital_payments_file_is_tracked_like_a_download(tmp_path, monkeypatch):
    from api import notify

    path = tmp_path / "dp.docx"
    path.write_bytes(word(TEXT))
    monkeypatch.setattr(notify, "_draft_attachment", lambda *a: path)
    monkeypatch.setattr(notify, "review_counts", lambda r: {"clean": 1, "flagged": 0, "not_auto_verified": 0})
    monkeypatch.setattr(notify.auto_store, "section_recipients", lambda s, db: [{"email": "ann@example.com", "name": "Ann"}])
    sent = []
    notify.notify_section_finished(None, section_slug="digital_payments", section_title="Digital Payments", period="Week ending 2026-12-18", review=None, is_dev=False,
                                   send_email=lambda to, s, b, attachments=(), **k: sent.append(attachments[0].read_bytes()) or True,
                                   on_attachment=lambda p, to: edited.hand_out(tmp_path, "digital_payments", "2026-12-18", p, "emailed", to))
    assert edited.state(tmp_path, "digital_payments", "2026-12-18")["handed"] == "emailed"
    got = edited.recognise(tmp_path, rewrite(sent[0], "stable", "volatile"))
    assert got[:2] == ("digital_payments", "2026-12-18")


def test_an_edited_version_stops_an_automatic_redraft(tmp_path, monkeypatch):
    from api import scheduler

    review = SimpleNamespace(section={"drafted_from": {"automatic": True, "files": []}}, decision=None, review_items=[])
    monkeypatch.setattr(scheduler.review_store, "load_latest_review", lambda *a, **k: review)
    monkeypatch.setattr(scheduler, "late_files", lambda *a: ["new"])
    deps = SimpleNamespace(db_path=None, root=None, snips_dir=None, worked_on=lambda s, w: False)
    due = lambda: scheduler.AutoScheduler._redraft_due(SimpleNamespace(_deps=deps), "digital_payments", None, "")
    assert due()
    deps.worked_on = lambda s, w: True
    assert not due()


def test_the_wrong_file_looks_unlike_the_draft():
    draft = edited.lines(word(TEXT))
    assert edited.alike(draft, edited.lines(word(["Something else entirely."], rows=()))) < edited.UNLIKE
    assert edited.alike(draft, edited.lines(word([*TEXT[:3], "New ending."]))) > edited.UNLIKE
