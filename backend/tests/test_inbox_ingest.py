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
