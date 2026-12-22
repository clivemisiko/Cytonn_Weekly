"""CBK primary-auction results for Treasury bills and bonds (public, free).

Used by the weekly Fixed Income section (fixed_income/weekly.py) for the week's T-bond
results, and by the Markets Reviews for the period's bond table.  The weekly T-bill
figures come from the CBK Weekly Bulletin's Table 4 (weekly/cbk_bulletin.py), which
prints this week's and the previous week's auctions side by side.

Where the results live.  Until CBK rebuilt its site (checked 2026-12-08) each listing page
linked one PDF per auction under /uploads/91_day_historical_treasury_bill_results/ and
/uploads/historical_treasury_bond_results/, newest first (switch and tap-sale results are
listed too, and skipped here).  Now the pages hold no result links: the results are two
server-side DataTables on centralbank.go.ke/statistics/treasury-bills-results/ and
.../treasury-bond-results/, which the page loads by POSTing ``statistics_datatable`` to
admin-ajax.php with a nonce printed in the page (``results_links``).  Each row links one PDF
under /wp-content/uploads/statistics/, its file name ending "DATED-07-12-2026"; the newest
come first.  A saved page in the old layout is still read, which is what the fixtures are.

Both PDFs have a text layer; pdfplumber's table extraction kerns digits apart
("1 6,546.14"), repaired by clean_pdf_number.  Rows are matched on their printed
labels, never on position alone, and a label that is not found leaves that
figure None rather than shifting the rest.
"""

from __future__ import annotations

import io
import json
import re
from datetime import date
from decimal import Decimal
from typing import Any, Callable, Optional
from urllib.parse import urljoin

import pdfplumber

from cytonn_weekly.common.formatting import NUMBER, PCT, TEXT, clean_pdf_number
from cytonn_weekly.common.http import http_get, http_post

CBK = "https://centralbank.go.ke"
TBILL_LISTING = f"{CBK}/treasury-bills/"
TBOND_LISTING = f"{CBK}/treasury-bonds/"
# The pages that hold the results lists (and, on each, the nonce the list's own script sends).
TBILL_RESULTS_PAGE = f"{CBK}/statistics/treasury-bills-results/"
TBOND_RESULTS_PAGE = f"{CBK}/statistics/treasury-bond-results/"
AJAX_URL = f"{CBK}/wp-admin/admin-ajax.php"
_ROWS_PER_CALL = 100   # one call returns this many rows (the T-bill list held 811 on 2026-12-08, the T-bond list 303)
_MAX_CALLS = 20

Getter = Callable[[str], bytes]
Poster = Callable[[str, dict[str, str]], bytes]

# Units and precision follow Cytonn Weekly #38.2026 (published 2026-09-27, still the newest
# issue on 2026-10-02), which reports this very auction (cbk_tbill_2026-09-28.pdf) in prose:
#   amounts in KES bn, 1 dp: "bids of Kshs 17.7 bn against the offered Kshs 8.0 bn" (CBK:
#     17,739.93 / 8,000.00 m); "accepted a total of Kshs 33.4 bn worth of bids out of Kshs
#     41.7 bn bids received" (CBK: 33,350.22 / 41,724.28 m).  CBK prints KES m; the parser
#     converts, so the stored value is already in the displayed unit.
#   subscription 1 dp: "translating to a subscription rate of 221.7%".  That is bids/offered
#     unrounded (221.749%), NOT CBK's printed performance rate (221.75, which half-up rounds
#     to 221.8%): rounding CBK's already-rounded figure double-rounds.  So subscription is
#     derived from the bids and the offer, never read from the performance-rate row.
#   yields 2 dp: "the yields on the 182-day decreased the most by 1.5 bps to 8.89% from 8.91%"
#     (CBK: 8.8949 / 8.9099).  NOTE, deliberate: the source itself varies.  The same issue
#     gives the 91-day "from 8.78%" in the auction paragraph and "from 8.8%" in the money
#     market paragraph.  That is the report's own inconsistency, not a bug here; 2 dp is
#     used throughout because it is never wrong to show the precision the source sometimes
#     drops.  Don't "fix" this to 1 dp.
#   coupons 1 dp: "FXD1/2019/020 has a fixed coupon rate of 12.9%" (CBK: 12.8730), and
#     "FXD3/2019/015 has a fixed coupon rate of 12.3%"; the offer: "seeking to raise Kshs
#     50.0 bn".  The issue prints no bond-auction results, so bond amounts and yields follow
#     the T-bill conventions above.
TBILL_COLUMNS = [
    {"key": "tenor", "label": "Tenor", "fmt": TEXT},
    {"key": "offered_kes_bn", "label": "Offered (Kshs bn)", "fmt": NUMBER, "decimals": 1},
    {"key": "bids_kes_bn", "label": "Bids (Kshs bn)", "fmt": NUMBER, "decimals": 1},
    {"key": "subscription_pct", "label": "Subscription", "fmt": PCT, "decimals": 1},
    {"key": "accepted_kes_bn", "label": "Accepted (Kshs bn)", "fmt": NUMBER, "decimals": 1},
    {"key": "avg_rate_pct", "label": "Average rate", "fmt": PCT, "decimals": 2},
    {"key": "prior_avg_rate_pct", "label": "Last auction", "fmt": PCT, "decimals": 2},
]

TBOND_COLUMNS = [
    {"key": "issue", "label": "Issue", "fmt": TEXT},
    {"key": "tenor", "label": "Tenor", "fmt": TEXT},
    {"key": "bids_kes_bn", "label": "Bids (Kshs bn)", "fmt": NUMBER, "decimals": 1},
    {"key": "subscription_pct", "label": "Subscription", "fmt": PCT, "decimals": 1},
    {"key": "accepted_kes_bn", "label": "Accepted (Kshs bn)", "fmt": NUMBER, "decimals": 1},
    {"key": "avg_rate_pct", "label": "Average rate", "fmt": PCT, "decimals": 2},
    {"key": "coupon_pct", "label": "Coupon", "fmt": PCT, "decimals": 1},
]

TENORS = ("91-day", "182-day", "364-day")


def _key(label: Optional[str]) -> str:
    return re.sub(r"[^a-z0-9]", "", (label or "").lower())


def _labelled_rows(tables: list[list[list[Optional[str]]]]) -> dict[str, list[Optional[str]]]:
    """{normalized label: the cells after it} across every table (first occurrence wins)."""
    out: dict[str, list[Optional[str]]] = {}
    for table in tables:
        for row in table:
            cells = list(row or [])
            for i, cell in enumerate(cells[:2]):
                if cell and str(cell).strip():
                    out.setdefault(_key(str(cell)), cells[i + 1:])
                    break
    return out


def _find(rows: dict[str, list[Optional[str]]], *prefixes: str) -> list[Optional[str]]:
    for p in prefixes:
        for k, v in rows.items():
            if k.startswith(p):
                return v
    return []


def _num(cells: list[Optional[str]], i: int) -> Optional[float]:
    try:
        return clean_pdf_number(cells[i]) if i < len(cells) else None
    except ArithmeticError:
        return None


def _bn(kes_m: Optional[float]) -> Optional[float]:
    """KES m as CBK prints it -> KES bn (Decimal, so no float noise lands on a rounding boundary)."""
    return None if kes_m is None else float(Decimal(repr(kes_m)) / 1000)


def _subscription(bids_kes_m: Optional[float], offered_kes_m: Optional[float]) -> Optional[float]:
    """Bids as a % of the offer, unrounded (see the conventions comment above TBILL_COLUMNS)."""
    if bids_kes_m is None or not offered_kes_m:
        return None
    return float(Decimal(repr(bids_kes_m)) * 100 / Decimal(repr(offered_kes_m)))


def latest_pdf_links(listing_html: str, folder: str) -> list[str]:
    """Absolute URLs of result PDFs under ``folder`` in page order (newest first on CBK's pages)."""
    hrefs = re.findall(r'href=["\']([^"\']*' + re.escape(folder) + r'/[^"\']+\.pdf)["\']', listing_html, flags=re.I)
    seen, out = set(), []
    for h in hrefs:
        url = urljoin(CBK + "/", h.replace("//uploads", "/uploads"))
        if url not in seen:
            seen.add(url)
            out.append(url)
    return out


_NONCE = re.compile(r'StatisticsServerSide\s*=\s*\{[^}]*"nonce"\s*:\s*"([0-9A-Za-z]+)"')
_POST_ID = re.compile(r"\bpost_id\s*=\s*(\d+)|\bpostid-(\d+)")
_ROW_PDF = re.compile(r"""href=\\?["']([^"'\\]+\.pdf)""", re.I)


# Value dates CBK prints in a list row's first cell ("07/09/2026"), by the file's URL.  The T-bill list renamed its files
# before 14 September 2026 to "0001_2698.pdf" with no date in the name, so for those the row's own date is the value date.
ROW_DATES: dict[str, date] = {}
_ROW_DATE = re.compile(r"^\s*(\d{1,2})/(\d{1,2})/(\d{4})\s*$")


def value_date_of(url: str, dotted: bool = False) -> Optional[date]:
    return link_value_date(url, dotted) or ROW_DATES.get(url)


def results_links(listing_url: str, results_page: str, folder: str, get: Getter = http_get, post: Poster = http_post,
                  since: Optional[date] = None, first_call_only: bool = False) -> list[str]:
    """Absolute URLs of the results PDFs, newest first.

    A page in the layout CBK used until late 2026 links them itself under ``folder`` and is read as before.  On the live
    site the listing page links none, so the list is asked for the way the results page's own script does: the nonce and
    post id printed in ``results_page`` go with ``statistics_datatable`` to admin-ajax.php, ``_ROWS_PER_CALL`` rows a
    call, newest first.  With ``since`` it stops after the first call that reaches a file older than that day, so a
    week's draft reads one call and the history backfill, which asks from years back, reads them all.  LookupError, saying why, when the page or the
    answer is not what this expects: a list never silently comes back empty because the page changed.
    """
    static = latest_pdf_links(get(listing_url).decode("utf-8", errors="replace"), folder)
    if static:
        return static
    page = get(results_page).decode("utf-8", errors="replace")
    nonce, ident = _NONCE.search(page), _POST_ID.search(page)
    if not nonce or not ident:
        raise LookupError(f"CBK's results page {results_page} does not print the list's nonce and post id, so its results "
                          "cannot be listed (the page has changed)")
    post_id = next(g for g in ident.groups() if g)
    out: list[str] = []
    for call in range(_MAX_CALLS):
        form = {"action": "statistics_datatable", "nonce": nonce.group(1), "post_id": post_id, "field_names": "[]",
                "stats_filters": "{}", "draw": str(call + 1), "start": str(call * _ROWS_PER_CALL), "length": str(_ROWS_PER_CALL)}
        try:
            reply = json.loads(post(AJAX_URL, form).decode("utf-8", errors="replace"))
        except ValueError:
            raise LookupError(f"CBK's results list at {results_page} did not answer with JSON") from None
        rows = reply.get("data") if isinstance(reply, dict) else None
        if not isinstance(rows, list):
            raise LookupError(f"CBK's results list at {results_page} refused the request: {reply!r:.200}")
        links = [urljoin(CBK + "/", h) for row in rows for cell in row for h in _ROW_PDF.findall(str(cell))]
        for row in rows:
            first = _ROW_DATE.match(str(row[0])) if row else None
            if first:
                for cell in row:
                    for h in _ROW_PDF.findall(str(cell)):
                        ROW_DATES[urljoin(CBK + "/", h)] = date(int(first.group(3)), int(first.group(2)), int(first.group(1)))
        out += [u for u in links if u not in out]
        if first_call_only:
            break
        dated = [d for d in (value_date_of(u, dotted=True) for u in links) if d]
        if len(rows) < _ROWS_PER_CALL or call * _ROWS_PER_CALL + len(rows) >= int(reply.get("recordsTotal") or 0):
            break
        if since is not None and dated and min(dated) < since:   # newest first: the rest of the list is older still
            break
    return out


def _tables_and_text(pdf_bytes: bytes) -> tuple[list, str]:
    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        return [t for p in pdf.pages for t in p.extract_tables()], "\n".join(p.extract_text() or "" for p in pdf.pages)


def _dated(text: str) -> Optional[str]:
    m = re.search(r"DATED\s+(\d{2})/(\d{2})/(\d{4})", text or "")
    return f"{m.group(3)}-{m.group(2)}-{m.group(1)}" if m else None


def _mn(cells: list[Optional[str]], i: int) -> Optional[float]:
    """A KSh mn amount cell as the net borrowing log reads it: the figure, 0.0 for a printed "-", None if absent."""
    if i < 0 or i >= len(cells) or cells[i] is None or not str(cells[i]).strip():
        return None
    if str(cells[i]).strip() in ("-", "–", "—"):
        return 0.0
    try:
        return clean_pdf_number(cells[i])
    except ArithmeticError:
        return None


def _total(parts: list[Optional[float]]) -> Optional[float]:
    """The exact sum of printed amounts (Decimal on each one's shortest form), or None if any is missing."""
    if not parts or any(p is None for p in parts):
        return None
    return float(sum((Decimal(repr(p)) for p in parts), Decimal(0)))


_NEXT_DATED = re.compile(r"NEXT\s+TREASURY\s+BILLS?\s+AUCTIONS?.*?DATED\s+(\d{2})/(\d{2})/(\d{4})", re.I | re.S)


def parse_tbill_results(tables: list, text: str = "") -> dict[str, Any]:
    """One row per tenor (91/182/364-day) from a T-bill results PDF's tables.

    For the net domestic borrowing log (fixed_income/net_borrowing.py), also, in KSh mn as
    printed: ``accepted_kes_m`` and ``redemptions_kes_m`` (section A's "Total Amount Accepted"
    and "Rollover / Redemptions", per tenor and ``total``, the printed TOTAL cell), and
    ``next_week_redemptions_kes_m`` with ``next_value_date`` (section C's "Redemptions" for the
    next auction).  A printed "-" is 0.0; a figure that is not found is None.  The printed
    "New Borrowing/Net Repayment" is unsigned and is never read.
    """
    rows = _labelled_rows(tables)
    offered = _find(rows, "amountoffered")
    bids = _find(rows, "bidsreceived")
    accepted = _find(rows, "totalamountaccepted")
    avg = _find(rows, "weightedaverageinterestrateofaccepted")
    comparative = {t: _find(rows, t.replace("-", "")) for t in ("91day", "182day", "364day")}
    due = _find(rows, "duedate")
    competitive, noncompetitive = _find(rows, "ofwhichcompetitive"), _find(rows, "noncompetitive")
    market = _find(rows, "marketweightedaverage")
    redeemed = _find(rows, "rolloverredemptions")
    out = []
    for i, tenor in enumerate(TENORS):
        comp = comparative[("91day", "182day", "364day")[i]]
        row = {
            "tenor": tenor, "offered_kes_bn": _bn(_num(offered, i)), "bids_kes_bn": _bn(_num(bids, i)),
            "subscription_pct": _subscription(_num(bids, i), _num(offered, i)), "accepted_kes_bn": _bn(_num(accepted, i)),
            "avg_rate_pct": _num(avg, i), "prior_avg_rate_pct": _num(comp, 1), "error": None,
            "due_date": _text_cell(due, i), "offered_kes_m": _num(offered, i), "bids_kes_m": _num(bids, i),
            "accepted_kes_m": _num(accepted, i), "competitive_kes_m": _num(competitive, i),
            "noncompetitive_kes_m": _num(noncompetitive, i), "market_rate_pct": _num(market, i),
            "redemptions_kes_m": _mn(redeemed, i),
        }
        if row["avg_rate_pct"] is None:
            row["error"] = f"{tenor} average rate not found in the results PDF"
        out.append(row)
    upcoming = _find(rows, "redemptions")   # section C's row; section A's label starts "Rollover"
    nxt = _NEXT_DATED.search(text or "")
    return {
        "auction_date": _dated(text), "rows": out,
        "accepted_kes_m": {**{t: _mn(accepted, i) for i, t in enumerate(TENORS)}, "total": _mn(accepted, len(TENORS))},
        "redemptions_kes_m": {**{t: _mn(redeemed, i) for i, t in enumerate(TENORS)}, "total": _mn(redeemed, len(TENORS))},
        "next_week_redemptions_kes_m": _mn(upcoming, 0),
        "next_value_date": f"{nxt.group(3)}-{nxt.group(2)}-{nxt.group(1)}" if nxt else None,
    }


# An issue number as CBK prints it: "FXD1/2019/020", "IFB1/2023/17", and "IFB1/2023/6.5" (a 6.5-year bond).
_BOND_CODE_ANY = re.compile(r"[A-Z]{2,4}\d?/\d{4}/\d{1,3}(?:\.\d)?")
_BOND_CODE = re.compile(rf"^{_BOND_CODE_ANY.pattern}$")
_TO_MATURITY = re.compile(r"\(([\d.]+)\s*years?\s+to\s+maturity\)", re.I)


def _years_to_maturity(tenor: Optional[str]) -> Optional[float]:
    """CBK prints a reopened bond's remaining life in its tenor cell: "Twenty (12.6 years to maturity)"."""
    m = _TO_MATURITY.search(tenor or "")
    return float(m.group(1)) if m else None


def _text_cell(cells: list[Optional[str]], i: int) -> Optional[str]:
    return " ".join(str(cells[i]).split()) if i < len(cells) and cells[i] and str(cells[i]).strip() else None


def _source_securities(text: str) -> Optional[str]:
    """The "SOURCE SECURITIES:" line of a switch auction's results, as CBK prints it; None for any other auction."""
    m = re.search(r"SOURCE SECURITIES?:\s*(.+?)(?:\n\s*DESTINATION|\n\s*\n|$)", text or "", re.I | re.S)
    return " ".join(m.group(1).split()) if m else None


def _tenor_row_codes(tables: list) -> list[str]:
    """Every issue number in the TENOR row, in column order, whichever cells they landed in.

    pdfplumber sometimes merges the first issue into the label cell ("TENOR FXD1/2024/010" then
    "FXD1/2008/020", the 22-07-2024 results), so the codes are read from the whole row.
    """
    for table in tables:
        for row in table:
            cells = [" ".join(str(c).split()) for c in (row or []) if c and str(c).strip()]
            if cells and cells[0].upper().startswith("TENOR"):
                return _BOND_CODE_ANY.findall(" ".join(cells))
    return []


def parse_tbond_results(tables: list, text: str = "") -> dict[str, Any]:
    """One row per bond issue from a T-bond results PDF's tables, plus the auction totals.

    Three layouts are in use: most results print an ISSUE NUMBER row and a TENOR row
    ("Twenty (12.6 years to maturity)"); some (13-07-2026) print the issue numbers in the
    TENOR row and no remaining life; tap sales (25-08-2025) print the issue numbers in a
    Tenor row too, and label the offer "Total Advertised Amount", the accepted amount "Total
    Bids Accepted at Cost" and the rate "Allocated average rate".  ``years_to_maturity`` is None
    there rather than derived from the due date (CBK's own figure is not the plain date gap:
    FXD1/2026/030 is "29.6 years to maturity" on 21-09-2026 though it falls due 13-Mar-2056).

    The figures are read by column position under the issue numbers, so the two must line up:
    if the bids row holds more per-bond figures than there are issue numbers (an issue number
    that was not recognised), this raises ValueError instead of putting one bond's figures under
    another's name.  That happened with the 2024 results before 2026-10-06 ("IFB1/2023/6.5" was
    not read as an issue number, and "TENOR FXD1/2024/010" was merged into the label cell).

    For the net domestic borrowing log, also, in KSh mn: ``accepted_kes_m``, the sum of the
    per-issue accepted cells (the printed total is rounded to a whole million where there are
    several issues: 17-08-2026 prints 312,027 for 312,027.34), and ``redemptions_kes_m``, the
    "Redemptions" row under "Purpose/ Application of funds" (0.0 for a printed "-"; None when the
    results state none, as a switch auction's do not).  "New Borrowing/Net Repayment" is printed
    unsigned and is read only to settle an empty "Redemptions" cell: equal to the accepted amount, nothing was redeemed.
    """
    rows = _labelled_rows(tables)
    issues =[c for c in _find(rows, "issuenumber") if c and str(c).strip()]
    tenors = _find(rows, "tenor")
    if not issues:
        coded = _tenor_row_codes(tables)
        if coded:
            issues, tenors = coded, []
    bids = _find(rows, "totalbidsreceived")
    figures = [c for c in bids if c and str(c).strip()]
    if issues and len(figures) > len(issues) + 1:  # one figure per bond, and at most one total after them
        raise ValueError(f"{len(figures)} bid figures under {len(issues)} recognised issue number(s) "
                         f"({', '.join(' '.join(str(i).split()) for i in issues)}): the columns do not line up")
    accepted = _find(rows, "amountaccepted", "totalbidsacceptedatcost")
    avg = _find(rows, "weightedaveragerateofaccepted", "allocatedaveragerate")
    coupon = _find(rows, "couponrate")
    due = _find(rows, "duedate")
    competitive, noncompetitive = _find(rows, "ofwhichcompetitive"), _find(rows, "noncompetitive")
    market, price = _find(rows, "marketweightedaveragerate"), _find(rows, "priceperkshs100")
    # One offer covers every issue in the auction (printed once, in the total column), and
    # CBK's per-issue performance rate is that issue's bids over it (43,803.82 / 60,000.00
    # = 73.006%, printed 73.01); derived here unrounded for the same double-rounding reason.
    offered = [c for c in _find(rows, "totalamountoffered", "totaladvertisedamount") if c and str(c).strip()]
    total_offered = clean_pdf_number(offered[-1]) if offered else None
    out = []
    for i, issue in enumerate(issues):
        tenor = " ".join(str(tenors[i]).split()) if i < len(tenors) and tenors[i] else None
        row = {
            "issue": " ".join(str(issue).split()), "tenor": tenor,
            "bids_kes_bn": _bn(_num(bids, i)), "subscription_pct": _subscription(_num(bids, i), total_offered),
            "accepted_kes_bn": _bn(_num(accepted, i)), "avg_rate_pct": _num(avg, i), "coupon_pct": _num(coupon, i),
            "years_to_maturity": _years_to_maturity(tenor), "acceptance_pct": _subscription(_num(accepted, i), _num(bids, i)),
            "due_date": _text_cell(due, i), "bids_kes_m": _num(bids, i), "accepted_kes_m": _num(accepted, i),
            "competitive_kes_m": _num(competitive, i), "noncompetitive_kes_m": _num(noncompetitive, i),
            "market_rate_pct": _num(market, i), "price": _num(price, i),
            "error": None,
        }
        if row["avg_rate_pct"] is None:
            row["error"] = f"{row['issue']} average rate not found in the results PDF"
        out.append(row)
    redeemed = [c for c in _find(rows, "redemptions") if c and str(c).strip()]
    accepted_total, redemptions = _total([_mn(accepted, i) for i in range(len(issues))]), _mn(redeemed, len(redeemed) - 1)
    borrowed = [c for c in _find(rows, "newborrowing") if c and str(c).strip()]
    # 14-12-2026 left the Redemptions cell empty where CBK prints "-" and printed all it accepted as new borrowing: nothing was redeemed
    if not redeemed and "redemptions" in rows and accepted_total and _mn(borrowed, len(borrowed) - 1) == accepted_total:
        redemptions = 0.0
    return {
        "auction_date": _dated(text) or _dated(text.replace("\n", " ")),
        "total_offered_kes_bn": _bn(total_offered), "total_offered_kes_m": total_offered,
        "source_securities": _source_securities(text),
        "total_subscription_pct": _subscription(_num(bids, len(issues)), total_offered),
        "rows": out,
        "accepted_kes_m": accepted_total,
        "redemptions_kes_m": redemptions,
    }


SKIPPED_NEWEST = 10      # how many of the listing's newest files are named when their file name carries no value date
SKIPPED_NEAR_DAYS = 7    # a file whose value date is this close to the window is named when it is left out
_LINK_DATE = re.compile(r"DATED[\s_-]+(\d{2})-(\d{2})-(\d{4})", re.I)
# Files of 2024 and before write the date every way: dots ("21.09.2024"), a space after a dot ("28.10. 2024"), a two-digit year
# ("08-04-24", "11-09-23.xlsx.pdf") and, in 2023, "DTD" for "DATED".
_LINK_DATE_DOTTED = re.compile(r"(?:DATED|DTD)[\s_-]+(\d{1,2})[-.]\s*(\d{2})[-.]\s*(\d{4}|\d{2})(?!\d)", re.I)


def link_value_date(url: str, dotted: bool = False) -> Optional[date]:
    """The value date CBK puts in a results PDF's file name ("... DATED 21-09-2026.pdf"); ``dotted`` also reads
    "DATED 21.09.2024" and the other forms older file names use, which the callers that look only at recent weeks never need."""
    m = (_LINK_DATE_DOTTED if dotted else _LINK_DATE).search(url.replace("%20", " "))
    if not m:
        return None
    year = int(m.group(3))
    return date(year + 2000 if year < 100 else year, int(m.group(2)), int(m.group(1)))


def link_kind(url: str) -> str:
    """``switch``, ``buyback``, ``tap`` (a tap sale) or ``primary``, from the results PDF's file name."""
    name = url.rsplit("/", 1)[-1].upper().replace("%20", " ")
    if "SWITCH" in name:
        return "switch"
    if "BUYBACK" in name.replace(" ", "").replace("-", ""):
        return "buyback"
    return "tap" if "TAP" in name.replace(" ", "") else "primary"


def fetch_period_tbonds(start: date, end: date, get: Getter = http_get, post: Poster = http_post) -> dict[str, Any]:
    """Every T-bond auction (primary, tap sale or switch) with a value date in ``start``..``end``, newest first.

    This is what the Markets Reviews' "Bond Issuances in <period>" table reports (checked
    against Q1'2026, H1'2026 and Q3'2026; periodic/fixed_income.py says which kinds each
    part of the table counts).  Each auction is the parsed PDF plus ``url``, ``kind`` and
    ``value_date``; one whose PDF cannot be read keeps its place with an ``error`` instead
    of vanishing.

    A buyback (CBK lists its results here too: "FEBRUARY BUYBACK AUCTION ... DATED 17-02-2025")
    is the government retiring bonds, not issuing them, so it is left out: H1'2026's "H1'2025
    Total" (offered 335.0, accepted 464.1) only reconciles without that one's 50.0 and 50.1.
    """
    links = results_links(TBOND_LISTING, TBOND_RESULTS_PAGE, "historical_treasury_bond_results", get, post, since=start)
    auctions: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []   # newest files left out for their name or a value date just outside the window; never changes what is included
    for n, url in enumerate(links):
        when, kind = link_value_date(url), link_kind(url)
        if when is None or not start <= when <= end or kind == "buyback":
            name = url.rsplit("/", 1)[-1]
            if when is None and n < SKIPPED_NEWEST:
                skipped.append({"file": name, "why": "its name has no \"DATED dd-mm-yyyy\", so no value date could be read"})
            elif when is not None and kind != "buyback" and abs((when - (start if when < start else end)).days) <= SKIPPED_NEAR_DAYS:
                skipped.append({"file": name, "why": f"its value date {when.isoformat()} is outside {start.isoformat()} to {end.isoformat()}"})
            continue
        auction: dict[str, Any] = {"url": url, "kind": kind, "value_date": when.isoformat()}
        try:
            tables, text = _tables_and_text(get(url))
            auction.update(parse_tbond_results(tables, text), error=None)
            if not auction["rows"]:
                auction["error"] = "no bond rows recognised in the results PDF"
        except Exception as exc:  # noqa: BLE001 - one unreadable PDF must not hide the others
            auction.update(rows=[], total_offered_kes_bn=None, error=f"{type(exc).__name__}: {exc}")
        auctions.append(auction)
    auctions.sort(key=lambda a: a["value_date"], reverse=True)
    return {"listing_url": TBOND_LISTING, "start": start.isoformat(), "end": end.isoformat(), "auctions": auctions,
            "skipped_files": skipped}


def fetch_period_tbills(start: date, end: date, get: Getter = http_get, dotted: bool = False,
                        post: Poster = http_post) -> dict[str, Any]:
    """Every weekly T-bill auction with a value date in ``start``..``end``, newest first.

    The counterpart of fetch_period_tbonds: each results PDF is taken by the value date in its
    file name ("... DATED 28-09-2026.pdf"), parsed, and returned with its ``url`` and
    ``value_date``; one that cannot be read keeps its place with an ``error``.  Files of 2024
    and before write the date with dots and are not matched unless ``dotted`` is set (the history backfill).
    """
    links = results_links(TBILL_LISTING, TBILL_RESULTS_PAGE, "91_day_historical_treasury_bill_results", get, post, since=start)
    auctions: list[dict[str, Any]] = []
    for url in links:
        when = value_date_of(url, dotted)
        if when is None or not start <= when <= end:
            continue
        auction: dict[str, Any] = {"url": url, "kind": "tbill", "value_date": when.isoformat()}
        try:
            tables, text = _tables_and_text(get(url))
            auction.update(parse_tbill_results(tables, text), error=None)
        except Exception as exc:  # noqa: BLE001 - one unreadable PDF must not hide the others
            auction.update(rows=[], error=f"{type(exc).__name__}: {exc}")
        auctions.append(auction)
    auctions.sort(key=lambda a: a["value_date"], reverse=True)
    return {"listing_url": TBILL_LISTING, "start": start.isoformat(), "end": end.isoformat(), "auctions": auctions}


def list_result_links(kind: str, get: Getter = http_get, post: Poster = http_post) -> list[str]:
    """The newest results file links CBK lists for ``kind`` ("tbill" or "tbond"), newest first, with no date needed in
    their names: the watcher uses it to notice a file whose name or date it could not place."""
    if kind == "tbond":
        return results_links(TBOND_LISTING, TBOND_RESULTS_PAGE, "historical_treasury_bond_results", get, post, first_call_only=True)
    return results_links(TBILL_LISTING, TBILL_RESULTS_PAGE, "91_day_historical_treasury_bill_results", get, post, first_call_only=True)


def fetch_latest_tbill_results(get: Getter = http_get, post: Poster = http_post) -> dict[str, Any]:
    """The newest T-bill auction's results.  Raises LookupError if the listing links no results PDF."""
    links = results_links(TBILL_LISTING, TBILL_RESULTS_PAGE, "91_day_historical_treasury_bill_results", get, post, since=date.max)
    if not links:
        raise LookupError(f"no T-bill results PDF linked from {TBILL_LISTING}")
    tables, text = _tables_and_text(get(links[0]))
    return {"source_url": links[0], **parse_tbill_results(tables, text)}


def fetch_latest_tbond_results(get: Getter = http_get, post: Poster = http_post) -> dict[str, Any]:
    """The newest primary T-bond auction's results (switch and tap-sale results skipped)."""
    links = [u for u in results_links(TBOND_LISTING, TBOND_RESULTS_PAGE, "historical_treasury_bond_results", get, post, since=date.max)
             if link_kind(u) == "primary"]
    if not links:
        raise LookupError(f"no T-bond results PDF linked from {TBOND_LISTING}")
    tables, text = _tables_and_text(get(links[0]))
    return {"source_url": links[0], **parse_tbond_results(tables, text)}
