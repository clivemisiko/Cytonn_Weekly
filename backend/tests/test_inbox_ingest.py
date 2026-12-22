from __future__ import annotations

from datetime import date, datetime
from email.message import EmailMessage
from pathlib import Path

import pytest

from api import inbox_ingest
from api.scheduler import NAIROBI_TZ, AutoScheduler
from cytonn_weekly.weekly import inputs as weekly_inputs
from cytonn_weekly.weekly.week import Week
from scripts.push_weekly_input import detect_slot
from tests.weekly_helpers import (  # noqa: F401 - text_pdfs fixture used by name
    WEEK,
    equities_workbook_bytes,
    fake_pdf,
    fi_workbook_bytes,
    kcb_daily_text,
    text_pdfs,
)


def _email_bytes(sender: str, msg_id: str, attachments: list[tuple[str, bytes]]) -> bytes:
    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = "weekly-inputs@cytonn.com"
    msg["Subject"] = "Weekly inputs"
    msg["Message-ID"] = msg_id
    msg.set_content("Attached.")
    for name, payload in attachments:
        maintype, subtype = ("application", "pdf") if name.endswith(".pdf") else (
            "application",
            "vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        msg.add_attachment(payload, maintype=maintype, subtype=subtype, filename=name)
    return msg.as_bytes()


class _FakeImap:
    def __init__(self, messages: dict[bytes, bytes]):
        self._messages = messages
        self.rfc822_fetches: list[bytes] = []

    def login(self, user: str, password: str):
        return "OK", [b"logged in"]

    def select(self, mailbox: str, readonly: bool = True):
        return "OK", [b"1"]

    def search(self, charset, *criteria):
        return "OK", [b" ".join(self._messages.keys())]

    def fetch(self, num: bytes, query: str):
        raw = self._messages[num]
        if "HEADER.FIELDS" in query:
            head = raw.split(b"\r\n\r\n", 1)[0] + b"\r\n\r\n"
            return "OK", [(b"1 (BODY[HEADER.FIELDS (MESSAGE-ID FROM)]", head)]
        self.rfc822_fetches.append(num)
        return "OK", [(b"1 (RFC822", raw)]

    def logout(self):
        return "BYE", []


def test_ingest_disabled_when_env_missing(tmp_path):
    res = inbox_ingest.ingest_week(WEEK, inputs_root=tmp_path)
    assert res == {"enabled": False, "checked_messages": 0, "stored": []}


def test_ingest_stores_kcb_and_current_workbooks_filters_senders_and_is_idempotent(monkeypatch, tmp_path, text_pdfs):
    monkeypatch.setenv("CYTONN_INGEST_EMAIL", "weekly-inputs@cytonn.com")
    monkeypatch.setenv("CYTONN_INGEST_PASSWORD", "app-password")
    monkeypatch.setenv("CYTONN_INGEST_ALLOWED_SENDERS", "@cytonn.com,@kcbgroup.com")

    mon_pdf = fake_pdf(kcb_daily_text(date(2026, 9, 28)))
    fri_pdf = fake_pdf(kcb_daily_text(WEEK.ending))
    eq_book = equities_workbook_bytes(WEEK, updated=True)
    fi_book = fi_workbook_bytes(WEEK, updated=True)
    stale_book = equities_workbook_bytes(WEEK, updated=False)

    fake = _FakeImap({
        b"1": _email_bytes("KCB Research <desk@kcbgroup.com>", "<m1@kcb>", [("scan1.pdf", mon_pdf), ("scan2.pdf", fri_pdf)]),
        b"2": _email_bytes("Analyst <ana@cytonn.com>", "<m2@cytonn>", [
            ("eq_master.xlsx", eq_book),
            ("fi_master.xlsx", fi_book),
            ("old_eq.xlsx", stale_book),
        ]),
        b"3": _email_bytes("External <spam@other.test>", "<m3@spam>", [("bad.pdf", fri_pdf)]),
    })

    res = inbox_ingest.ingest_week(WEEK, inputs_root=tmp_path, imap_factory=lambda *_: fake)
    assert res["enabled"] is True
    assert res["checked_messages"] == 3
    stored_names = {item["stored_name"] for item in res["stored"]}
    assert stored_names == {
        "kcb_daily_2026-09-28.pdf",
        "kcb_daily_2026-10-02.pdf",
        "equities_workbook.xlsx",
        "fi_workbook.xlsx",
    }

    loaded = weekly_inputs.WeeklyInputs(WEEK, tmp_path)
    assert date(2026, 9, 28) in loaded.kcb_daily
    assert WEEK.ending in loaded.kcb_daily
    assert loaded.equities_book is not None
    assert loaded.fi_book is not None
    assert all(e.get("from_mailbox") for e in weekly_inputs.read_manifest(WEEK, tmp_path).values())

    # Second poll skips already-seen Message-IDs before fetching RFC822 bodies
    fake.rfc822_fetches.clear()
    res2 = inbox_ingest.ingest_week(WEEK, inputs_root=tmp_path, imap_factory=lambda *_: fake)
    assert res2["stored"] == []
    assert fake.rfc822_fetches == []


def test_equities_waits_for_both_workbook_and_friday_kcb_before_cutoff(tmp_path, text_pdfs):
    class _DummyDeps:
        root = tmp_path

    scheduler = AutoScheduler(_DummyDeps())  # type: ignore[arg-type]
    fri_evening = datetime(2026, 10, 2, 20, 30, tzinfo=NAIROBI_TZ)
    dp_at = datetime(2026, 10, 3, 0, 15, tzinfo=NAIROBI_TZ)
    cutoff_at = datetime(2026, 10, 3, 8, 0, tzinfo=NAIROBI_TZ)

    # Monday KCB alone is not enough before cutoff
    weekly_inputs.store(WEEK, weekly_inputs.KCB_DAILY, fake_pdf(kcb_daily_text(date(2026, 9, 28))), "mon.pdf", tmp_path)
    assert scheduler._section_ready("equities", WEEK, fri_evening, dp_at, cutoff_at, force=False) is False

    # Adding Friday KCB without the workbook still waits
    weekly_inputs.store(WEEK, weekly_inputs.KCB_DAILY, fake_pdf(kcb_daily_text(WEEK.ending)), "fri.pdf", tmp_path)
    assert scheduler._section_ready("equities", WEEK, fri_evening, dp_at, cutoff_at, force=False) is False

    # Adding this week's Equities workbook unlocks immediate pre-cutoff drafting
    weekly_inputs.store(WEEK, weekly_inputs.EQUITIES_WORKBOOK, equities_workbook_bytes(WEEK, updated=True), "eq.xlsx", tmp_path)
    assert scheduler._section_ready("equities", WEEK, fri_evening, dp_at, cutoff_at, force=False) is True


def test_push_weekly_input_detect_slot(tmp_path, text_pdfs):
    assert detect_slot(Path("eq.xlsx"), WEEK, equities_workbook_bytes(WEEK, updated=True)) == weekly_inputs.EQUITIES_WORKBOOK
    assert detect_slot(Path("fi.xlsx"), WEEK, fi_workbook_bytes(WEEK, updated=True)) == weekly_inputs.FI_WORKBOOK
    assert detect_slot(Path("kcb.pdf"), WEEK, fake_pdf(kcb_daily_text(WEEK.ending))) == weekly_inputs.KCB_DAILY


PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


def _image_email(msg_id: str, subject: str, filename: str, payload: bytes = PNG, sender: str = "Analyst <ana@cytonn.com>") -> bytes:
    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = "weekly-inputs@cytonn.com"
    msg["Subject"] = subject
    msg["Message-ID"] = msg_id
    msg.set_content("Attached.")
    msg.add_attachment(payload, maintype="image", subtype="png", filename=filename)
    return msg.as_bytes()


def test_snip_sector_names_one_sector_or_none():
    assert inbox_ingest.snip_sector("Hospitality snip.png", "") == "hospitality"
    assert inbox_ingest.snip_sector("IMG_1.png", "Land and housing snips") is None
    assert inbox_ingest.snip_sector("IMG_1.png", "Weekly real estate: Land") == "land"
    assert inbox_ingest.snip_sector("mixed-use.png", "Infrastructure") == "mixed_use"
    assert inbox_ingest.snip_sector("IMG_1.png", "Weekly snips") is None
    assert inbox_ingest.snip_sector("landscape.png", "") is None


def test_ingest_files_a_snip_by_the_sector_in_its_name_or_subject_and_reports_unplaced_ones(monkeypatch, tmp_path):
    monkeypatch.setenv("CYTONN_INGEST_EMAIL", "weekly-inputs@cytonn.com")
    monkeypatch.setenv("CYTONN_INGEST_PASSWORD", "app-password")
    snips_root = tmp_path / "snips"
    fake = _FakeImap({
        b"1": _image_email("<s1@cytonn>", "Weekly snips: Hospitality", "IMG_0001.png"),
        b"2": _image_email("<s2@cytonn>", "Weekly snips", "residential.png", PNG + b"\x01"),
        b"3": _image_email("<s3@cytonn>", "Weekly snips", "IMG_0003.png", PNG + b"\x02"),
    })

    res = inbox_ingest.ingest_week(WEEK, inputs_root=tmp_path / "inputs", imap_factory=lambda *_: fake, snips_root=snips_root)

    assert sorted(item["sector"] for item in res["stored"]) == ["hospitality", "residential"]
    assert res["unplaced"] == ["IMG_0003.png"]
    from cytonn_weekly.real_estate import snips as snip_store

    filed = snip_store.list_snips(WEEK.ending, snips_root)
    assert sorted(e["sector"] for e in filed) == ["hospitality", "residential"]
    assert all(e["confirmed"] is False and e["text"] is None for e in filed)

    fake.rfc822_fetches.clear()
    again = inbox_ingest.ingest_week(WEEK, inputs_root=tmp_path / "inputs", imap_factory=lambda *_: fake, snips_root=snips_root)
    assert again["stored"] == [] and fake.rfc822_fetches == []
    assert len(snip_store.list_snips(WEEK.ending, snips_root)) == 2


def test_an_emailed_duplicate_snip_is_not_filed_twice(monkeypatch, tmp_path):
    monkeypatch.setenv("CYTONN_INGEST_EMAIL", "weekly-inputs@cytonn.com")
    monkeypatch.setenv("CYTONN_INGEST_PASSWORD", "app-password")
    snips_root = tmp_path / "snips"
    fake = _FakeImap({
        b"1": _image_email("<d1@cytonn>", "Land", "a.png"),
        b"2": _image_email("<d2@cytonn>", "Land", "b.png"),
    })
    res = inbox_ingest.ingest_week(WEEK, inputs_root=tmp_path / "inputs", imap_factory=lambda *_: fake, snips_root=snips_root)
    assert len(res["stored"]) == 1
    assert res["unplaced"] == []


def _seed_user(db_path, email: str, role: str = "analyst") -> None:
    from api import auth
    from cytonn_weekly import db as database

    now = datetime.now().isoformat(timespec="seconds")
    conn = database.open_db(db_path)
    try:
        with conn.transaction():
            conn.insert(
                "INSERT INTO users (email, name, role, password_hash, password_set_at, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (email, email.split("@")[0], role, auth._hash_password("correct-horse-1"), now, now), "user_id")
    finally:
        conn.close()


def _intake_env(monkeypatch, allowed: str = "@cytonn.com") -> None:
    monkeypatch.setenv("CYTONN_INGEST_EMAIL", "weekly-inputs@cytonn.com")
    monkeypatch.setenv("CYTONN_INGEST_PASSWORD", "app-password")
    if allowed:
        monkeypatch.setenv("CYTONN_INGEST_ALLOWED_SENDERS", allowed)


def test_receipt_goes_to_the_sender_on_the_thread_and_copies_the_assigned_analyst(monkeypatch, tmp_path, text_pdfs):
    from cytonn_weekly import auto_store

    _intake_env(monkeypatch)
    db_path = tmp_path / "app.db"
    _seed_user(db_path, "eq@cytonn.com")
    auto_store.set_assignments({"equities": "eq@cytonn.com"}, db_path)

    msg = EmailMessage()
    msg["From"] = "Analyst <ana@cytonn.com>"
    msg["To"] = "weekly-inputs@cytonn.com"
    msg["Subject"] = "Friday files"
    msg["Message-ID"] = "<r1@cytonn>"
    msg.set_content("Attached.")
    msg.add_attachment(equities_workbook_bytes(WEEK, updated=True), maintype="application",
                       subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet", filename="eq.xlsx")
    msg.add_attachment(PNG, maintype="image", subtype="png", filename="IMG_0003.png")
    msg.add_attachment(equities_workbook_bytes(WEEK, updated=False), maintype="application",
                       subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet", filename="old.xlsx")
    fake = _FakeImap({b"1": msg.as_bytes()})

    sent: list[dict] = []

    def capture(to, subject, body, *, html=None, cc=None, in_reply_to=None):
        sent.append({"to": to, "subject": subject, "body": body, "html": html, "cc": cc, "in_reply_to": in_reply_to})
        return True

    inbox_ingest.ingest_week(WEEK, inputs_root=tmp_path / "inputs", db_path=db_path, imap_factory=lambda *_: fake,
                             snips_root=tmp_path / "snips", send_reply=capture)
    assert len(sent) == 1
    mail = sent[0]
    assert mail["to"] == ["ana@cytonn.com"]
    assert mail["subject"] == "Re: Friday files"
    assert mail["in_reply_to"] == "<r1@cytonn>"
    assert mail["cc"] == ["eq@cytonn.com"]
    assert "Equities workbook: equities_workbook.xlsx" in mail["body"]
    assert "IMG_0003.png" in mail["body"] and "no Real Estate sector named" in mail["body"]
    assert "old.xlsx" in mail["body"] and "Not used" in mail["body"]
    for line in ("Filed: Equities workbook: equities_workbook.xlsx", "Not filed: IMG_0003.png", "Not used: old.xlsx"):
        assert line in mail["html"]

    sent.clear()
    inbox_ingest.ingest_week(WEEK, inputs_root=tmp_path / "inputs", db_path=db_path, imap_factory=lambda *_: fake,
                             snips_root=tmp_path / "snips", send_reply=capture)
    assert sent == []


def test_no_receipt_without_a_sender_list_or_to_an_automatic_message(monkeypatch, tmp_path):
    sent: list[tuple] = []

    def capture(to, subject, body, **kw):
        sent.append((to, subject))
        return True

    _intake_env(monkeypatch, allowed="")
    fake = _FakeImap({b"1": _image_email("<n1@x>", "Land", "a.png", sender="Anyone <anyone@other.test>")})
    inbox_ingest.ingest_week(WEEK, inputs_root=tmp_path / "inputs", imap_factory=lambda *_: fake,
                             snips_root=tmp_path / "snips", send_reply=capture)
    assert sent == []

    _intake_env(monkeypatch)
    auto = EmailMessage()
    auto["From"] = "Robot <robot@cytonn.com>"
    auto["To"] = "weekly-inputs@cytonn.com"
    auto["Subject"] = "Land"
    auto["Message-ID"] = "<n2@cytonn>"
    auto["Auto-Submitted"] = "auto-replied"
    auto.set_content("x")
    auto.add_attachment(PNG + b"\x07", maintype="image", subtype="png", filename="b.png")
    fake = _FakeImap({b"1": auto.as_bytes()})
    inbox_ingest.ingest_week(WEEK, inputs_root=tmp_path / "inputs", imap_factory=lambda *_: fake,
                             snips_root=tmp_path / "snips", send_reply=capture)
    assert sent == []


def test_a_reply_mail_carries_the_thread_headers_cc_and_the_automatic_mark(monkeypatch):
    from api import notify

    monkeypatch.setenv("CYTONN_SMTP_HOST", "smtp.example.test")
    monkeypatch.setenv("CYTONN_SMTP_FROM", "weekly-inputs@cytonn.com")
    captured = {}

    class FakeSmtp:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def starttls(self):
            pass

        def send_message(self, msg, from_addr=None, to_addrs=None):
            captured.update(msg=msg, to_addrs=to_addrs)

    monkeypatch.setattr(notify.smtplib, "SMTP", FakeSmtp)
    assert notify.send_plain_email(["ana@cytonn.com"], "Re: x", "body", cc=["eq@cytonn.com", "ana@cytonn.com"], in_reply_to="<r1@cytonn>")
    msg = captured["msg"]
    assert msg["In-Reply-To"] == "<r1@cytonn>" and msg["References"] == "<r1@cytonn>"
    assert msg["Auto-Submitted"] == "auto-replied"
    assert msg["Cc"] == "eq@cytonn.com"
    assert captured["to_addrs"] == ["ana@cytonn.com", "eq@cytonn.com"]


def _dated_image_email(msg_id: str, subject: str, sent: datetime, filename: str = "a.png", payload: bytes = PNG) -> bytes:
    from email.utils import format_datetime

    msg = EmailMessage()
    msg["From"] = "Analyst <ana@cytonn.com>"
    msg["To"] = "weekly-inputs@cytonn.com"
    msg["Subject"] = subject
    msg["Message-ID"] = msg_id
    msg["Date"] = format_datetime(sent)
    msg.set_content("Attached.")
    msg.add_attachment(payload, maintype="image", subtype="png", filename=filename)
    return msg.as_bytes()


def test_a_long_folded_subject_and_message_id_still_get_a_receipt(monkeypatch, tmp_path):
    from datetime import timezone

    _intake_env(monkeypatch)
    long_subject = "Weekly Real Estate snips for the Land sector and everything else the team collected this week " * 2
    long_id = "<" + "x" * 90 + "@mail.example.test>"
    fake = _FakeImap({b"1": _dated_image_email(long_id, long_subject, datetime.now(timezone.utc))})
    sent: list[dict] = []

    def capture(to, subject, body, *, html=None, cc=None, in_reply_to=None):
        sent.append({"subject": subject, "in_reply_to": in_reply_to})
        return True

    inbox_ingest.ingest_week(WEEK, inputs_root=tmp_path / "inputs", imap_factory=lambda *_: fake,
                             snips_root=tmp_path / "snips", send_reply=capture)
    assert len(sent) == 1
    assert "\n" not in sent[0]["subject"] and "\r" not in sent[0]["subject"]
    assert sent[0]["subject"].startswith("Re: Weekly Real Estate snips")
    assert sent[0]["in_reply_to"] == long_id


def test_old_mail_is_filed_but_never_answered(monkeypatch, tmp_path):
    from datetime import timedelta, timezone

    _intake_env(monkeypatch)
    now = datetime.now(timezone.utc)
    fake = _FakeImap({
        b"1": _dated_image_email("<old@cytonn>", "Land", now - timedelta(days=30), "old.png"),
        b"2": _dated_image_email("<new@cytonn>", "Land", now - timedelta(hours=1), "new.png", PNG + b"\x09"),
    })
    sent: list[str] = []

    def capture(to, subject, body, **kw):
        sent.append(body)
        return True

    res = inbox_ingest.ingest_week(WEEK, inputs_root=tmp_path / "inputs", imap_factory=lambda *_: fake,
                                   snips_root=tmp_path / "snips", send_reply=capture)
    assert len(res["stored"]) == 2
    assert len(sent) == 1


def test_the_reply_window_can_be_set(monkeypatch):
    from datetime import timedelta, timezone

    msg = EmailMessage()
    msg["Date"] = __import__("email.utils", fromlist=["format_datetime"]).format_datetime(datetime.now(timezone.utc) - timedelta(hours=5))
    assert inbox_ingest._too_old_to_answer(msg) is False
    monkeypatch.setenv(inbox_ingest.REPLY_MAX_AGE_HOURS_ENV, "2")
    assert inbox_ingest._too_old_to_answer(msg) is True
    del msg["Date"]
    assert inbox_ingest._too_old_to_answer(msg) is False
