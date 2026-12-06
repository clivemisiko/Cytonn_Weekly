from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Callable, Optional

from cytonn_weekly.common import sources as source_store
from cytonn_weekly.common.computed import computed_block
from cytonn_weekly.equities import companies as company_list
from cytonn_weekly.review.blocks import unavailable_block

from .metrics import bank_results
from .statement import Statement, StatementRefused, read_statement

# The tables bank_results works out, in the order the issue prints them. "capital" and "cross_bank" are worked out too
# and are not laid out here yet: how the issue prints them is part of the results rules still to be agreed.
TABLES_SHOWN = (("balance_sheet", "Balance sheet"), ("balance_ratios", "Balance sheet ratios"),
                ("income_statement", "Income statement"), ("income_ratios", "Income statement ratios"))

NO_ROW_SET = ("{name}'s results statement was read, but the tables the issue prints for it have not been mapped, so no "
              "figures are worked out for it.")
NO_ROW_SET_UNBLOCK = ("The tables the issue prints for {name}, so each printed row can be mapped to a line of its "
                      "statement (equities/results/metrics.py, TABLES).")
NO_PERIOD = "{name}'s statement was read but prints no period dates over its figures, so there is nothing to work out."
NO_PERIOD_UNBLOCK = "A copy of the statement whose columns are dated (e.g. 30-Sep-26)."


@dataclass
class Found:
    """One bank's results statement, as saved among this week's sources."""
    company: Any
    statement: Statement
    source_id: str
    url: str


def statements_for(week_end: date, root: Optional[Path] = None, companies: Optional[list[Any]] = None,
                   read: Callable[[Path, str], Statement] = read_statement) -> tuple[list[Found], list[str]]:
    """The results statements among the week's saved sources, and notes on files that could not be read.

    Nothing is fetched here: the gather already reads each company's own site and saves what it finds, a PDF included
    (``common/sources.py`` keeps the raw file). A saved PDF is a results statement when the reader accepts it, so no
    guess is made from a file's name or its link text.
    """
    found: list[Found] = []
    notes: list[str] = []
    for c in company_list.load() if companies is None else companies:
        if not getattr(c, "bank", ""):
            continue            # an insurer: its statement is not in the banks' disclosure layout
        for s in source_store.list_for(c.name, week_end, root):
            path = source_store.raw_path(s.id, root)
            if path is None or path.suffix.lower() != ".pdf":
                continue
            try:
                statement = read(path, c.bank)
            except StatementRefused:
                continue        # most of a company's saved PDFs are not results statements
            except Exception as exc:   # noqa: BLE001 - pdfplumber raises many kinds for a damaged file
                notes.append(f"{c.name}: a PDF saved this week could not be read ({exc}).")
                continue
            found.append(Found(c, statement, s.id, s.url))
            break               # one statement a company a week
    return found, notes


def _cell(figure: dict[str, Any]) -> str:
    """A figure's display string, or a dash when it could not be worked out (the reason is on the figure)."""
    return figure["display"] if "display" in figure else "-"


def _table_md(heading: str, rows: list[dict[str, Any]]) -> str:
    head = f"| {heading} | Previous | Current | Change |\n| --- | --- | --- | --- |\n"
    return head + "".join(f"| {r['label']} | {_cell(r['previous'])} | {_cell(r['current'])} | {_cell(r['change'])} |\n"
                          for r in rows)


def period_of(statement: Statement) -> Optional[date]:
    """The period the tables are worked out at: the latest the statement prints."""
    return max(statement.periods) if statement.periods else None


def blocks_for(found: list[Found]) -> list[dict[str, Any]]:
    """One block a bank: its tables as checked figures, or a named unavailable saying what is missing.

    The block's heading is the bank and its period. How the issue words that heading, which banks qualify in a week and
    what is said about them in prose are the results rules still to be agreed with the equities analyst; none of them is
    guessed here.
    """
    blocks: list[dict[str, Any]] = []
    for f in found:
        name, bank = f.company.name, f.company.bank
        block_id = f"results_{bank}"
        period = period_of(f.statement)
        if period is None:
            blocks.append(unavailable_block(block_id, f"{name} results", NO_PERIOD.format(name=name),
                                            NO_PERIOD_UNBLOCK))
            continue
        worked = bank_results(f.statement, period, bank)
        if "unavailable" in worked:
            blocks.append(unavailable_block(block_id, f"{name} results", NO_ROW_SET.format(name=name),
                                            NO_ROW_SET_UNBLOCK.format(name=name)))
            continue
        body, figures = [], []
        for key, heading in TABLES_SHOWN:
            rows = worked.get(key) or []
            if not rows:
                continue
            body.append(_table_md(heading, rows))
            for row in rows:
                figures += [row[c] for c in ("previous", "current", "change") if "display" in row[c]]
        blocks.append(computed_block(block_id, f"{name} results, period ended {period.isoformat()}",
                                     "\n".join(body), figures, sources=[{"name": name, "url": f.url}]))
    return blocks
