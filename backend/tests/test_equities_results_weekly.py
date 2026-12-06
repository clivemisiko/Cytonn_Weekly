"""The week's results statements turned into section blocks (equities/results/weekly.py)."""

from dataclasses import dataclass
from datetime import date
from pathlib import Path

import pytest

from cytonn_weekly.equities.results import weekly
from cytonn_weekly.equities.results.statement import StatementRefused, read_statement

SOURCES = Path(__file__).parent / "fixtures" / "sources"
PERIOD = date(2026, 9, 30)


@dataclass
class FakeCompany:
    name: str
    bank: str


@dataclass
class FakeSource:
    id: str
    url: str


def found_for(bank: str, name: str) -> weekly.Found:
    path = SOURCES / f"results_{bank}_2026-09-30.pdf"
    if not path.is_file():
        pytest.skip(f"no saved statement fixture for {bank}")
    return weekly.Found(FakeCompany(name, bank), read_statement(path, bank), "src1", "https://example.test/results.pdf")


def test_a_mapped_bank_becomes_one_block_of_checked_figures():
    blocks = weekly.blocks_for([found_for("equity", "Equity Group Holdings")])
    assert len(blocks) == 1
    block = blocks[0]
    assert block["kind"] == "computed" and block["id"] == "results_equity"
    assert "Equity Group Holdings" in block["title"] and "2026-09-30" in block["title"]
    assert block["figures"], "the block carries the figures the checker verifies"
    assert all("display" in f and "inputs" in f for f in block["figures"])
    for heading in ("Balance sheet", "Income statement"):
        assert heading in block["body_md"]
    assert block["sources"] == [{"name": "Equity Group Holdings", "url": "https://example.test/results.pdf"}]


def test_a_bank_whose_tables_are_not_mapped_is_a_named_unavailable():
    blocks = weekly.blocks_for([found_for("coop", "Co-operative Bank of Kenya")])
    assert len(blocks) == 1 and blocks[0]["kind"] == "unavailable"
    assert blocks[0]["id"] == "results_coop"
    assert "Co-operative Bank of Kenya" in blocks[0]["reason"]
    assert "TABLES" in blocks[0]["unblock"]          # it says what would unblock it


def test_the_period_is_the_latest_the_statement_prints():
    assert weekly.period_of(found_for("equity", "Equity Group Holdings").statement) == PERIOD


def test_a_saved_pdf_that_is_not_a_statement_is_passed_over(monkeypatch):
    """Most of a company's saved PDFs are ordinary pages; only the reader decides which is a statement."""
    company = FakeCompany("Equity Group Holdings", "equity")
    monkeypatch.setattr(weekly.source_store, "list_for", lambda *a, **k: [FakeSource("a", "u1"), FakeSource("b", "u2")])
    monkeypatch.setattr(weekly.source_store, "raw_path", lambda sid, root=None: Path(f"/tmp/{sid}.pdf"))

    def read(path, bank):
        if path.name == "a.pdf":
            raise StatementRefused("No row of period dates was found over the figures.")
        return read_statement(SOURCES / "results_equity_2026-09-30.pdf", bank)

    found, notes = weekly.statements_for(date(2026, 10, 2), companies=[company], read=read)
    assert notes == []
    assert len(found) == 1 and found[0].source_id == "b"       # the second PDF is the statement


def test_an_insurer_is_never_read_as_a_bank_statement(monkeypatch):
    called = []
    monkeypatch.setattr(weekly.source_store, "list_for", lambda *a, **k: called.append(1) or [])
    found, notes = weekly.statements_for(date(2026, 10, 2), companies=[FakeCompany("Britam", "")])
    assert (found, notes, called) == ([], [], [])


def test_a_damaged_pdf_is_reported_and_does_not_stop_the_section(monkeypatch):
    monkeypatch.setattr(weekly.source_store, "list_for", lambda *a, **k: [FakeSource("a", "u1")])
    monkeypatch.setattr(weekly.source_store, "raw_path", lambda sid, root=None: Path("/tmp/a.pdf"))

    def read(path, bank):
        raise ValueError("file is damaged")

    found, notes = weekly.statements_for(date(2026, 10, 2), companies=[FakeCompany("KCB Group", "kcb")], read=read)
    assert found == []
    assert len(notes) == 1 and "KCB Group" in notes[0] and "could not be read" in notes[0]


def test_only_the_first_statement_of_a_company_is_taken(monkeypatch):
    monkeypatch.setattr(weekly.source_store, "list_for", lambda *a, **k: [FakeSource("a", "u1"), FakeSource("b", "u2")])
    monkeypatch.setattr(weekly.source_store, "raw_path", lambda sid, root=None: Path(f"/tmp/{sid}.pdf"))
    read = lambda path, bank: read_statement(SOURCES / "results_equity_2026-09-30.pdf", bank)
    found, _ = weekly.statements_for(date(2026, 10, 2), companies=[FakeCompany("Equity Group Holdings", "equity")], read=read)
    assert len(found) == 1 and found[0].source_id == "a"


def test_every_bank_company_has_a_key_and_every_insurer_has_none():
    from cytonn_weekly.equities import companies as company_list
    loaded = company_list.load()
    assert [c.name for c in loaded if c.kind == "bank" and not c.bank] == []
    assert [c.name for c in loaded if c.kind == "insurer" and c.bank] == []
