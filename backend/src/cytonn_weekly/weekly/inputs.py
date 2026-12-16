"""This week's inputs: the files an analyst uploads for one report week, and where they are kept.

Each Friday the analysts send their workbooks and the KCB IB reports; the analyst
uploads them on the start screen.  They are kept under the data directory, never in the
repository tree::

    <CYTONN_DATA_DIR>/inputs/weekly/<week-ending date>/
        equities_workbook.xlsx   fi_workbook.xlsx
        kcb_daily_<date>.pdf     (one per trading day, named by the date printed in it)
        kcb_weekly.pdf           cbk_bulletin.pdf        nse_yield_curve.pdf
        manifest.json            (what each stored file is and the date read from it)
        notes.json               (what the analyst typed: the bidding range, the previous issue)

An upload is checked before it is stored: its size, that it is the kind of file its slot
takes (a PDF or an Excel workbook, by its first bytes, not its name), and that it reads as
the document the slot is for.  The date is read from the file itself; a KCB daily report
is filed under the date printed in it, and one for a day outside the week is refused.
Nothing about a file is guessed from its name.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
import logging
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from collections import OrderedDict
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from cytonn_weekly import paths
from cytonn_weekly.common import atomic
from cytonn_weekly.digital_payments import workbook as dp_workbook
from cytonn_weekly.weekly import cbk_bulletin, equities_workbook, fi_workbook, kcb, nse_yield_curve
from cytonn_weekly.weekly.week import Week, day_text, week_ending_of
from cytonn_weekly.weekly.workbook import Workbook, WorkbookError

MAX_BYTES = 30 * 1024 * 1024
PDF_MAGIC = b"%PDF"
XLSX_MAGIC = b"PK\x03\x04"

EQUITIES_WORKBOOK = "equities_workbook"
FI_WORKBOOK = "fi_workbook"
DP_WORKBOOK = "dp_workbook"
KCB_DAILY = "kcb_daily"
KCB_WEEKLY = "kcb_weekly"
CBK_BULLETIN = "cbk_bulletin"
NSE_YIELD_CURVE = "nse_yield_curve"

NOTE_KEYS = ("bidding_range", "inflation_projection", "previous_issue", "as_at")
MAX_NOTE = 2000


class InputError(ValueError):
    """An upload that is refused, with the reason shown to the analyst."""


@dataclass(frozen=True)
class Slot:
    slug: str
    title: str
    kind: str            # "xlsx" | "pdf"
    optional: bool
    per_day: bool        # one file per trading day
    fetchable: bool      # the tool can fetch it itself
    help: str
    sections: tuple[str, ...] = ()   # the weekly sections whose draft reads it (a test records the reads and checks this)


SLOTS: tuple[Slot, ...] = (
    Slot(EQUITIES_WORKBOOK, "Equities workbook", "xlsx", False, False, False,
         "The equities team's workbook, updated for the Friday (index levels, turnover, foreign flows, "
         "market P/E, Universe of Coverage).", sections=("equities",)),
    Slot(FI_WORKBOOK, "Fixed income workbook", "xlsx", True, False, False,
         "Optional. The fixed income mastersheet, updated for the week's auction. The draft no longer needs it: "
         "T-bills, money market funds, Eurobonds and government borrowing are typed on the weekly form or read from "
         "CBK's own bulletins and results. Upload it only to cross-check those against the mastersheet; a difference "
         "shows as a flagged item.", sections=("fixed_income",)),
    Slot(KCB_DAILY, "KCB IB daily trading reports", "pdf", False, True, False,
         "One per trading day, Monday to Friday. Each is filed under the date printed in it.", sections=("equities",)),
    Slot(KCB_WEEKLY, "KCB IB weekly trading report", "pdf", False, False, False,
         "The Friday's weekly report: week-on-week moves and the daily foreign flows.", sections=("equities",)),
    Slot(CBK_BULLETIN, "CBK Weekly Bulletin", "pdf", False, False, True,
         "The Friday's bulletin. It can be fetched from centralbank.go.ke, or uploaded.", sections=("fixed_income", "equities")),
    Slot(NSE_YIELD_CURVE, "NSE yield curve", "pdf", True, False, False,
         "Optional. Shown beside the T-bond bidding range as context only. Without it the fixed income workbook's "
         "'NSE Yield Curve' sheet supplies the week's curve.", sections=("fixed_income",)),
    Slot(DP_WORKBOOK, "Digital Payments workbook", "xlsx", True, False, False,
         "Optional. Its P/Es are checked by company name and its Year Open against the first trading day's close; "
         "differences show as warnings on the Digital Payments review.", sections=("digital_payments",)),
)
BY_SLUG = {s.slug: s for s in SLOTS}   # every slot, hidden ones too: an upload to it, and a file already stored, still read

# On: KCB IB's weekly report is offered as an upload slot again (panel, readiness, agent tools) and the help texts point to it.
# Off: the slot is hidden everywhere and never required; a weekly report already stored is still read exactly as before.
SHOW_KCB_WEEKLY = False

# Off: the NSE yield curve slot is hidden everywhere, since the fixed income workbook's 'NSE Yield Curve' sheet supplies the
# curve; a PDF already stored, or sent to the upload route, is still read and still wins over the workbook.
SHOW_NSE_YIELD_CURVE = False


def visible_slots() -> tuple[Slot, ...]:
    """The slots offered to analysts: every slot but KCB IB's weekly report and the NSE yield curve while their switches are off."""
    return tuple(s for s in SLOTS if (SHOW_KCB_WEEKLY or s.slug != KCB_WEEKLY) and (SHOW_NSE_YIELD_CURVE or s.slug != NSE_YIELD_CURVE))

# Set by tests (conftest redirects it), so nothing is ever written under the real data directory.
_DEFAULT_ROOT: Optional[Path] = None


def inputs_root(root: Optional[Path] = None) -> Path:
    return Path(root) if root is not None else (_DEFAULT_ROOT or paths.DATA_DIR / "inputs" / "weekly")


def week_dir(week: Week, root: Optional[Path] = None) -> Path:
    return inputs_root(root) / week.ending.isoformat()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _manifest_path(week: Week, root: Optional[Path]) -> Path:
    return week_dir(week, root) / "manifest.json"


def read_manifest(week: Week, root: Optional[Path] = None) -> dict[str, Any]:
    path = _manifest_path(week, root)
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _write_manifest(week: Week, root: Optional[Path], manifest: dict[str, Any]) -> None:
    atomic.write_atomic(_manifest_path(week, root), json.dumps(manifest, indent=1, sort_keys=True))


# ---------------------------------------------------------------------------
# Identifying an upload
# ---------------------------------------------------------------------------

def _check_bytes(slot: Slot, data: bytes) -> None:
    if not data:
        raise InputError(f"{slot.title}: the file is empty. Check you picked the right file and upload it again.")
    if len(data) > MAX_BYTES:
        raise InputError(f"{slot.title}: the file is {len(data) / 1_048_576:.1f} MB and the limit is "
                         f"{MAX_BYTES // 1_048_576} MB. Upload a smaller copy of the file.")
    if slot.kind == "pdf" and not data.startswith(PDF_MAGIC):
        raise InputError(f"{slot.title}: this is not a PDF file. Download the document again as a PDF and upload that.")
    if slot.kind == "xlsx" and not data.startswith(XLSX_MAGIC):
        raise InputError(f"{slot.title}: this is not an Excel workbook (.xlsx). If it is an older .xls file, open it in Excel, "
                         "save it as .xlsx and upload that.")


def equities_workbook_date(book: Workbook) -> Optional[date]:
    """The newest Friday the workbook's P/E series has a row for."""
    sheet = book.sheet(equities_workbook.VALUATION_SHEET)
    for r in range(1, min(sheet.max_row, 40) + 1):
        c = sheet.cell(r, 1)
        if c.day is not None and sheet.cell(r, 2).number is not None:
            return c.day
    return None


def fi_workbook_date(book: Workbook) -> Optional[date]:
    """The date the workbook's money market fund table is "as published on"."""
    sheet = book.sheet(fi_workbook.MMF_SHEET)
    for c in sheet.find_all(lambda s: s.startswith("money market fund yield for fund managers as published on")):
        if day := fi_workbook.mmf_title_date(c.value):
            return day
    return None


def identify(slot: Slot, data: bytes, week: Week) -> dict[str, Any]:
    """Read the upload as its slot's document: {read_date, matches, stored_name, note}.  InputError if it is not one."""
    _check_bytes(slot, data)
    try:
        if slot.slug == EQUITIES_WORKBOOK:
            read = equities_workbook_date(equities_workbook.open_equities_workbook(data, slot.title))
            # its date: the newest Friday its P/E series has a row for
            return _found(read, read in week.report_dates, "equities_workbook.xlsx", "")
        if slot.slug == FI_WORKBOOK:
            read = fi_workbook_date(fi_workbook.open_fi_workbook(data, slot.title))
            # its date: the date its money market fund table is published on; the Friday, or the as-at day of a holiday
            # week, as read_mmf_table takes it
            return _found(read, read in week.report_dates, "fi_workbook.xlsx", "")
        if slot.slug == DP_WORKBOOK:
            read = dp_workbook.read_dp_workbook(dp_workbook.open_dp_workbook(data, slot.title)).price_date
            # its date: the date of the newest price column
            return _found(read, read == week.ending, "dp_workbook.xlsx", "")
        if slot.slug in (KCB_DAILY, KCB_WEEKLY):
            report = kcb.parse_kcb_pdf(data)
            wanted = kcb.DAILY if slot.slug == KCB_DAILY else kcb.WEEKLY
            if report.kind != wanted:
                raise InputError(f"{slot.title}: this is KCB's {report.kind} report, dated "
                                 f"{day_text(report.report_date)}, not a {wanted} one. Upload it under KCB's "
                                 f"{report.kind} report instead.")
            if slot.slug == KCB_DAILY:
                if report.report_date not in week.trading_days:
                    raise InputError(f"{slot.title}: the report itself prints the date {day_text(report.report_date)}. This week "
                                     f"needs reports for {day_text(week.monday)} to {day_text(week.as_at)}. The date is "
                                     "read from inside the report, not from the file name, so renaming the file does "
                                     "not change it. Upload the reports for those days, or choose the week this "
                                     "report belongs to.")
                return _found(report.report_date, True, f"kcb_daily_{report.report_date.isoformat()}.pdf",
                              "; ".join(report.problems))
            return {**_found(report.report_date, report.report_date in week.report_dates, "kcb_weekly.pdf", "; ".join(report.problems)),
                    "parsed": report}
        if slot.slug == CBK_BULLETIN:
            bulletin = cbk_bulletin.parse_bulletin(data)
            return {**_found(bulletin.issue_date, bulletin.issue_date in week.report_dates, "cbk_bulletin.pdf",
                             "; ".join(bulletin.problems), bulletin.notices), "parsed": bulletin}
        if slot.slug == NSE_YIELD_CURVE:
            curve = nse_yield_curve.parse_yield_curve(data)
            return _found(curve.curve_date, week.monday <= curve.curve_date <= week.ending, "nse_yield_curve.pdf", "")
    except InputError:
        raise
    except (WorkbookError, kcb.KcbParseError, cbk_bulletin.BulletinParseError,
            nse_yield_curve.YieldCurveParseError) as exc:
        raise InputError(f"{slot.title}: {exc}")
    except Exception as exc:  # noqa: BLE001 - a file the parser chokes on is refused, never half-read
        raise InputError(f"{slot.title}: the file could not be read as this document. Check it opens normally, then upload it "
                         "again. If it still fails, report it with the file name.")
    raise InputError(f"unknown input {slot.slug!r}")


def _found(read: Optional[date], matches: bool, stored_name: str, note: str,
           notices: Optional[list[dict[str, Any]]] = None) -> dict[str, Any]:
    return {"read_date": read.isoformat() if read else None, "matches": bool(matches), "stored_name": stored_name,
            "note": note, "notices": notices or []}


# ---------------------------------------------------------------------------
# Storing and listing
# ---------------------------------------------------------------------------

_SAFE_NAME = re.compile(r"[^A-Za-z0-9 ._()'&,-]")


def store(week: Week, slug: str, data: bytes, filename: str = "", root: Optional[Path] = None,
          fetched_from: Optional[str] = None, db_path: Optional[Path] = None, record: bool = True,
          from_mailbox: bool = False) -> dict[str, Any]:
    """Check and keep one upload; returns its manifest entry.  InputError (nothing stored) if it is refused."""
    slot = BY_SLUG.get(slug)
    if slot is None:
        raise InputError(f"unknown input {slug!r}")
    found = identify(slot, data, week)
    folder = week_dir(week, root)
    entry = {
        "slot": slug, "stored_name": found["stored_name"], "read_date": found["read_date"], "matches": found["matches"],
        "note": found["note"], "notices": found["notices"], "size": len(data), "sha256": hashlib.sha256(data).hexdigest(),
        "original_name": _SAFE_NAME.sub("_", filename or "")[:160], "received_at": _now(),
        "fetched_from": fetched_from,
        **({"from_mailbox": True} if from_mailbox else {}),
    }
    with atomic.GUARD:   # two uploads at once (five KCB days) must not each write a manifest without the other's entry
        atomic.write_atomic(folder / found["stored_name"], data)
        manifest = read_manifest(week, root)
        manifest[found["stored_name"]] = entry
        _write_manifest(week, root, manifest)
    if record and found.get("parsed") is not None:
        from cytonn_weekly.history import weekly as history   # imported here: history imports the analyst form, which imports this module

        history.record_upload(week, slug, found["parsed"], entry, db_path)   # published figures, once per series and date; never raises
    return entry


@atomic.locked
def remove(week: Week, stored_name: str, root: Optional[Path] = None) -> bool:
    manifest = read_manifest(week, root)
    if stored_name not in manifest:
        return False
    path = week_dir(week, root) / stored_name
    if path.is_file():
        path.unlink()
    del manifest[stored_name]
    _write_manifest(week, root, manifest)
    return True


def read_notes(week: Week, root: Optional[Path] = None) -> dict[str, str]:
    path = week_dir(week, root) / "notes.json"
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return {}
    return {k: str(v) for k, v in data.items() if k in NOTE_KEYS and isinstance(v, str) and v.strip()}


@atomic.locked
def write_notes(week: Week, notes: dict[str, Optional[str]], root: Optional[Path] = None) -> dict[str, str]:
    kept = read_notes(week, root)
    for key, value in notes.items():
        if key not in NOTE_KEYS:
            raise InputError(f"unknown note {key!r}")
        text = " ".join((value or "").split())
        if key == "as_at" and text:
            try:
                Week(week.ending, date.fromisoformat(text))
            except ValueError as exc:
                raise InputError(str(exc) if "weekday" in str(exc) or "holiday" in str(exc)
                                 else "As-at date: type it as YYYY-MM-DD, e.g. 2026-12-24.")
        if len(text) > MAX_NOTE:
            raise InputError(f"{key.replace('_', ' ').capitalize()}: {len(text)} characters typed and the limit is {MAX_NOTE}. "
                             f"Shorten it by {len(text) - MAX_NOTE}.")
        if text:
            kept[key] = text
        else:
            kept.pop(key, None)
    atomic.write_atomic(week_dir(week, root) / "notes.json", json.dumps(kept, indent=1, sort_keys=True))
    return kept


def _file_view(entry: dict[str, Any]) -> dict[str, Any]:
    return {k: entry.get(k) for k in ("stored_name", "read_date", "matches", "note", "notices", "size", "original_name",
                                      "received_at", "fetched_from", "from_mailbox")}


def status(week: Week, root: Optional[Path] = None) -> dict[str, Any]:
    """What the panel shows: per slot, what was received, the date read from it, and whether it is this week's."""
    notes = read_notes(week, root)
    week = week.with_as_at(date.fromisoformat(notes["as_at"]) if "as_at" in notes else None)
    manifest = read_manifest(week, root)
    folder = week_dir(week, root)
    present = {name: e for name, e in manifest.items() if (folder / name).is_file()}
    slots = []
    for slot in visible_slots():
        files = sorted((e for e in present.values() if e.get("slot") == slot.slug), key=lambda e: e["stored_name"])
        view: dict[str, Any] = {"slug": slot.slug, "title": slot.title, "kind": slot.kind, "optional": slot.optional,
                                "per_day": slot.per_day, "fetchable": slot.fetchable, "help": slot.help, "sections": list(slot.sections)}
        if slot.per_day:
            by_day = {e["read_date"]: e for e in files}
            view["days"] = [{"date": d.isoformat(), "weekday": d.strftime("%A"), "received": d.isoformat() in by_day,
                             "file": _file_view(by_day[d.isoformat()]) if d.isoformat() in by_day else None}
                            for d in week.trading_days]
            view["received"] = bool(files)
            view["complete"] = all(d["received"] for d in view["days"])
        else:
            view["file"] = _file_view(files[0]) if files else None
            view["received"] = bool(files)
            view["complete"] = bool(files) and bool(files[0].get("matches"))
        slots.append(view)
    from cytonn_weekly.weekly import chart_uploads
    return {"week_ending": week.ending.isoformat(), "monday": week.monday.isoformat(),
            "previous_friday": week.previous_friday.isoformat(), "as_at": week.as_at.isoformat(),
            "previous_as_at": week.previous_as_at.isoformat(), "holiday_note": week.holiday_note, "slots": slots, "notes": notes,
            "max_bytes": MAX_BYTES, "charts": chart_uploads.status(week, root), "chart_max_bytes": chart_uploads.MAX_BYTES}


# ---------------------------------------------------------------------------
# Reading the stored inputs back, for the section builders
# ---------------------------------------------------------------------------

# Parsed files, shared across requests: (kind, path, mtime_ns, size) -> the parse. A replaced file has a new key, so it is parsed again.
# ponytail: a fixed count, not a byte budget; each entry is at most one stored file (MAX_BYTES) plus what was read from it.
_PARSED: "OrderedDict[tuple, Any]" = OrderedDict()
_PARSED_LOCK = threading.Lock()
_PARSED_MAX = 6
_INFLIGHT: dict[tuple, threading.Event] = {}   # keys being parsed now: other callers for the key wait instead of parsing too


def _fresh(parsed: Any) -> Any:
    """What one request gets: never the cached object itself, so what a reader records on it stays in that request."""
    return parsed.shared_copy() if isinstance(parsed, Workbook) else copy.deepcopy(parsed)


class WeeklyInputs:
    """One week's stored inputs, parsed on first use.  A missing input is None, never an error."""

    def __init__(self, week: Week, root: Optional[Path] = None, old_books: bool = False):
        self.week = week
        self.root = root
        self._cache: dict[str, Any] = {}
        self.loads: dict[str, str] = {}   # parsed file kind -> "parsed", for the timing log
        # The form and the rows export open a workbook for an earlier week, or with no date; a draft never does (earlier()).
        self.old_books = old_books
        self.ignored: set[str] = set()    # stored names of the workbooks a draft asked for and was refused
        typed = self.notes.get("as_at")   # the as-at date the analyst set for the week, if any
        if typed:
            self.week = week.with_as_at(date.fromisoformat(typed))

    def _path(self, name: str) -> Optional[Path]:
        path = week_dir(self.week, self.root) / name
        return path if path.is_file() else None

    def _once(self, key: str, load: Callable[[], Any]) -> Any:
        if key not in self._cache:
            self._cache[key] = load()
        return self._cache[key]

    def _parsed(self, key: str, name: str, parse: Callable[[bytes], Any]) -> Any:
        def load() -> Any:
            path = self._path(name)
            if path is None:
                return None
            st = path.stat()   # before the read: a file replaced in between is cached under the old key, never served stale
            ident = (key, str(path.resolve()), st.st_mtime_ns, st.st_size)
            for attempt in (1, 2):
                with _PARSED_LOCK:
                    parsed = _PARSED.get(ident)
                    if parsed is not None:
                        _PARSED.move_to_end(ident)
                    elif attempt == 1 and ident in _INFLIGHT:
                        waiting = _INFLIGHT[ident]   # another caller is parsing this file: wait for its result
                    else:
                        waiting = None
                        _INFLIGHT.setdefault(ident, threading.Event())
                if parsed is not None:
                    self.loads[key] = "from cache"
                    return _fresh(parsed)
                if waiting is None:
                    break
                waiting.wait()   # set whether that parse worked or failed; a failure leaves no entry, so this caller parses
            self.loads[key] = "parsed"
            try:
                parsed = parse(path.read_bytes())
                with _PARSED_LOCK:
                    _PARSED[ident] = parsed
                    while len(_PARSED) > _PARSED_MAX:
                        _PARSED.popitem(last=False)
            finally:
                with _PARSED_LOCK:
                    done = _INFLIGHT.pop(ident, None)
                if done is not None:
                    done.set()
            return _fresh(parsed)

        return self._once(key, load)

    def warm(self, slugs: tuple[str, ...] = (EQUITIES_WORKBOOK, FI_WORKBOOK)) -> None:
        """Run the form's own read (analyst.status) for each section whose workbook is named, so the next request finds the parse,
        the sheets read, the formulas workbook and the KCB weekly parse cached.  The status itself is dropped at once."""
        from cytonn_weekly.weekly import analyst   # analyst.py imports this module

        for section in dict.fromkeys(_WARM_SECTIONS[s] for s in slugs if s in _WARM_SECTIONS):
            started = time.perf_counter()
            analyst.status(self.week, self.root, section)
            # WARNING, not INFO: nothing configures the cytonn_weekly loggers, so only WARNING reaches docker logs.
            _log.warning("workbook warm-up: week ending %s, %s form read in %.1f s", self.week.ending.isoformat(), section,
                         time.perf_counter() - started)

    def earlier(self, stored_name: str) -> bool:
        """Whether a stored workbook's own date (identify) falls in an earlier week than this one, or cannot be read, so it
        cannot be shown to hold this week.  One for a later week is not earlier: a draft still reads it, warned (Analyst.book_stale)."""
        def load() -> bool:
            entry = self.entry(stored_name)
            if entry is None or entry.get("matches"):
                return False
            read = entry.get("read_date")
            return read is None or week_ending_of(date.fromisoformat(read)) < self.week.ending

        return self._once(f"earlier:{stored_name}", load)

    def _book(self, key: str, name: str, parse: Callable[[bytes], Any]) -> Optional[Workbook]:
        # Every builder reads a workbook through here, so an earlier one gives no figure to any part, not even a second reading.
        if not self.old_books and self.earlier(name):
            self.ignored.add(name)
            return None
        return self._parsed(key, name, parse)

    @property
    def equities_book(self) -> Optional[Workbook]:
        return self._book("eq", "equities_workbook.xlsx", lambda b: equities_workbook.open_equities_workbook(b))

    @property
    def fi_book(self) -> Optional[Workbook]:
        return self._book("fi", "fi_workbook.xlsx", lambda b: fi_workbook.open_fi_workbook(b))

    def hidden_sheet_lines(self) -> list[str]:
        """A warning for each hidden sheet a draft read a value from, in the equities and fixed income workbooks it has opened."""
        return [line for key in ("eq", "fi") if (book := self._cache.get(key)) is not None for line in book.hidden_lines()]

    @property
    def dp_book(self) -> Optional[Workbook]:
        return self._parsed("dp", "dp_workbook.xlsx", lambda b: dp_workbook.open_dp_workbook(b))

    @property
    def kcb_weekly(self) -> Optional[kcb.KcbReport]:
        return self._parsed("kcbw", "kcb_weekly.pdf", kcb.parse_kcb_pdf)

    @property
    def kcb_daily(self) -> dict[date, kcb.KcbReport]:
        def load() -> dict[date, kcb.KcbReport]:
            out = {}
            for day in self.week.trading_days:
                path = self._path(f"kcb_daily_{day.isoformat()}.pdf")
                if path:
                    out[day] = kcb.parse_kcb_pdf(path.read_bytes())
            return out

        return self._once("kcbd", load)

    @property
    def bulletin(self) -> Optional[cbk_bulletin.Bulletin]:
        return self._parsed("bulletin", "cbk_bulletin.pdf", cbk_bulletin.parse_bulletin)

    @property
    def yield_curve(self) -> Optional[nse_yield_curve.YieldCurve]:
        """The uploaded NSE yield curve PDF, else the week's column of the fixed income workbook's 'NSE Yield Curve' sheet."""
        curve = self._parsed("curve", "nse_yield_curve.pdf", nse_yield_curve.parse_yield_curve)
        if curve is not None:
            return curve

        def from_workbook() -> Optional[nse_yield_curve.YieldCurve]:
            book = self.fi_book
            try:
                return fi_workbook.read_yield_curve(book, self.week) if book is not None else None
            except WorkbookError:
                return None

        return self._once("curve_wb", from_workbook)

    @property
    def notes(self) -> dict[str, str]:
        return self._once("notes", lambda: read_notes(self.week, self.root))

    @property
    def analyst(self):
        """The analysts' own figures: typed on the weekly form, else read from the uploaded workbook (weekly/analyst.py)."""
        from cytonn_weekly.weekly.analyst import Analyst   # analyst.py imports this module

        return self._once("analyst", lambda: Analyst(self))

    def entry(self, stored_name: str) -> Optional[dict[str, Any]]:
        """A stored file's manifest entry (the date read from it and whether it is this week's), or None if it is not stored."""
        entry = read_manifest(self.week, self.root).get(stored_name)
        return entry if entry is not None and self._path(stored_name) is not None else None

    def matches(self, stored_name: str) -> Optional[bool]:
        """Whether a stored file's own date is this week's (None if it is not stored)."""
        entry = read_manifest(self.week, self.root).get(stored_name)
        return None if entry is None else bool(entry.get("matches"))

    @property
    def cache_dir(self) -> Path:
        """Where slow readings (OCR) of fetched documents are remembered, beside the weekly inputs."""
        return inputs_root(self.root).parent / "ocr_cache"

    @property
    def results_dir(self) -> Path:
        """Where CBK's auction result files are kept with their hashes (fixed_income/net_borrowing.py)."""
        return inputs_root(self.root).parent / "cbk_results"


# ---------------------------------------------------------------------------
# Warming the parsed-workbook cache in the background (after a restart, after an upload)
# ---------------------------------------------------------------------------

_WARM_PROPS = {EQUITIES_WORKBOOK: "equities_book", FI_WORKBOOK: "fi_book"}
_WARM_SECTIONS = {EQUITIES_WORKBOOK: "equities", FI_WORKBOOK: "fixed_income"}   # analyst.EQ and analyst.FI
# One worker: one workbook parsed at a time, so a warm-up never doubles the memory of a parse on a small box.
_WARMER = ThreadPoolExecutor(max_workers=1, thread_name_prefix="workbook-warm")
_log = logging.getLogger(__name__)
# A week's form read also parses its KCB weekly PDF and the previous week's workbooks into _PARSED, so _PARSED_MAX holds about two
# weeks of a real visit; a third would only evict itself.  Warmed oldest first, so anything evicted is the older week's.
WARM_WEEKS = 2


def _warm_now(weeks: Optional[list[Week]], root: Optional[Path], slugs: tuple[str, ...]) -> None:
    started = time.perf_counter()
    try:
        weeks = weeks if weeks is not None else recent_weeks(root)
        for week in reversed(weeks):   # oldest first, so the newest week is the last used and the last the cache evicts
            WeeklyInputs(week, root).warm(slugs)
    except Exception:  # noqa: BLE001 - a failed warm-up only means the first request parses, as before
        _log.exception("warming the parsed-workbook cache failed")
        return
    _log.info("warmed the parsed-workbook cache for %d week(s) in %.1f s", len(weeks), time.perf_counter() - started)


def recent_weeks(root: Optional[Path] = None, count: int = WARM_WEEKS) -> list[Week]:
    """The newest weeks whose equities or fixed income workbook is for that week by the form's own rule (stored, and not for an
    earlier week or undated: WeeklyInputs.earlier), newest first.  A folder holding only an earlier week's workbook is passed over."""
    folder = inputs_root(root)
    found = []
    for child in sorted(folder.iterdir(), reverse=True) if folder.is_dir() else []:
        try:
            week = Week(date.fromisoformat(child.name))
        except ValueError:
            continue
        reader = WeeklyInputs(week, root)
        names = (f"{slug}.xlsx" for slug in _WARM_PROPS)
        if any(reader._path(name) is not None and not reader.earlier(name) for name in names):
            found.append(week)
        if len(found) == count:
            break
    return found


def warm_in_background(weeks: Optional[list[Week]] = None, root: Optional[Path] = None,
                       slugs: tuple[str, ...] = tuple(_WARM_PROPS)) -> Future:
    """Queue a warm-up on the warm thread and return at once; with no weeks, the most recent ones that have inputs."""
    return _WARMER.submit(_warm_now, weeks, root, slugs)
