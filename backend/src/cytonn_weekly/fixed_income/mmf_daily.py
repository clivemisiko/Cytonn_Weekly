"""The daily money market fund ranking: an analyst uploads a snip of any newspaper's fund table, checks what was read, and gets the
one-page PDF (``mmf_ranking.render_pdf``).  It is separate from the weekly report, which uses Friday's table only.

A day is a folder under ``<data>/mmf_daily/<yyyy-mm-dd>/`` holding the snip (named by its sha256), its reading, the analyst's corrections,
and, once generated, ``ranking.pdf`` and ``ranking.json`` (the history: past days stay there until the day's snip is removed).  The reading is
the weekly fund snip's (two readings of the image at two sizes, a cell kept only when they agree, so ``fund_snip.read_page``), with a
fallback row finder for a layout without the Daily Nation's "Kenya Shilling | USD" column (``_rows_of``).  The same list of funds as the
weekly's table decides which shilling funds are ranked (``fund_snip.classify``); USD funds are all ranked.  Nothing is guessed: a cell
the two readings did not agree on, a fund not yet decided, or a fund twice stops the PDF, and the message says which.

The page's newspaper is a free-text label kept with the day and never printed on the PDF (the team's sheet prints none).
"""

from __future__ import annotations

import hashlib
import json
import re
import statistics
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from cytonn_weekly.common import atomic
from cytonn_weekly.fixed_income import mmf_ranking
from cytonn_weekly.weekly import fund_snip
from cytonn_weekly.weekly import nse_price_list as ocr
from cytonn_weekly.weekly.fund_snip import Word, match_key
from cytonn_weekly.weekly.inputs import InputError, inputs_root

MAX_BYTES = fund_snip.MAX_BYTES
MAX_SOURCE = 60
CYTONN_SUFFIX = " ( Dial *809# or download Cytonn App)"   # as the team's sheet prints Cytonn's own fund
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
_USD_WORD = re.compile(r"(?i)\b(usd|us\s*dollars?|dollars?)\b")
_CURRENCY_TAIL = re.compile(r"(?i)\s*\b(usd|kenya\s*shillings?|kes)\s*$")


_WEEKDAYS = ("MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY", "SATURDAY", "SUNDAY")
_MONTHS = ("JANUARY", "FEBRUARY", "MARCH", "APRIL", "MAY", "JUNE", "JULY", "AUGUST", "SEPTEMBER", "OCTOBER", "NOVEMBER", "DECEMBER")
_D, _Y = r"(?P<d>[0-9OIL]{1,2})(?:ST|ND|RD|TH)?", r"(?P<y>2[0O][0-9OIL]{2})"
_M = "(?P<m>" + "|".join(_MONTHS) + ")"
# The weekend papers carry the weekday in their name: "SATURDAY NATION NOVEMBER 14, 2026".
_PRINTED = [re.compile(f"(?P<w>{'|'.join(_WEEKDAYS)})(?:NATION|STANDARD)?{order}") for order in (_M + _D + _Y, _D + _M + _Y)]
_AS_DIGITS = str.maketrans("OIL", "011")


def parse_day(text: str) -> date:
    """The day a ranking is for.  InputError, in words, when it is not a date or has not come."""
    try:
        day = date.fromisoformat(text) if _DAY.fullmatch(text or "") else None
    except ValueError:
        day = None
    if day is None:
        raise InputError(f"'{text}' is not a date. Choose the day the table was published.")
    if day > date.today():
        raise InputError("That day has not come yet. Choose the day the table was published.")
    return day


def _base(root: Optional[Path]) -> Path:
    return inputs_root(root).parent / "mmf_daily"


def _dir(day: date, root: Optional[Path]) -> Path:
    return _base(root) / day.isoformat()


def _json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


# ---------------------------------------------------------------------------
# Reading: the weekly snip's reader first, then a row finder that needs no currency column
# ---------------------------------------------------------------------------

def _rows_of(words: list[Word], width: float) -> list[dict[str, Any]]:
    """Fund rows of one reading of a snip with no currency column: a name, the right-most percentage-like figure as the rate, USD when the name says so."""
    words = [w for w in words if not fund_snip._NOISE.match(w[4].strip())]
    if not words:
        raise ValueError("no text was read from the image")
    out = []
    for line in fund_snip._lines(words, max(3.0, 0.5 * statistics.median(w[3] - w[1] for w in words))):
        line.sort(key=lambda w: w[0])
        figures = [w for w in line if fund_snip._FIGURE.match(w[4].strip()) and fund_snip._rate(w[4])]
        body = " ".join(w[4].strip() for w in line if w not in figures)
        name = fund_snip.LEADING_FIGURE.sub("", _CURRENCY_TAIL.sub("", body).strip())   # a leading rank or a neighbour's figure is not part of the name
        if figures and re.search(r"[A-Za-z]{3}", name):
            rate = fund_snip._rate(max(figures, key=lambda w: w[2])[4])
            out.append({"y": sum((w[1] + w[3]) / 2 for w in line) / len(line), "name": name,
                        "currency": "USD" if _USD_WORD.search(body) else "KES", "rate": rate})
    if not out:
        raise ValueError("no fund row (a name with a rate beside it) was found in the image")
    return out


def read_page(data: bytes, engine: Optional[ocr.Engine] = None) -> list[dict[str, Any]]:
    """The fund rows of a snip.  ValueError, saying why, when no fund row is found by either reader."""
    engine = engine or ocr.rapidocr_engine()
    try:
        return fund_snip.read_page(data, engine)
    except ValueError:
        image = fund_snip._decode(data)
        readings = [[(x0 / s, y0 / s, x1 / s, y1 / s, t) for x0, y0, x1, y1, t in engine(ocr._enlarge(image, s))] for s in fund_snip.SCALES]
        return fund_snip.rows_from_readings(readings, image.shape[1], _rows_of)


def date_in(text: str) -> Optional[date]:
    """The paper's date in text read off it ("DAILYNATIONTHURSDAY,DECEMBER17,2026").  Only a date that states its weekday, and states it
    rightly, counts: the page prints other dates, and a misread digit almost always breaks the match.  None when there is not exactly one."""
    text, found = re.sub(r"[^A-Z0-9]", "", text.upper()), set()
    for pattern in _PRINTED:
        for m in pattern.finditer(text):
            try:
                day = date(int(m["y"].translate(_AS_DIGITS)), _MONTHS.index(m["m"]) + 1, int(m["d"].translate(_AS_DIGITS)))
            except ValueError:
                continue
            if _WEEKDAYS[day.weekday()] == m["w"] and day <= date.today():
                found.add(day)
    return found.pop() if len(found) == 1 else None


def printed_day(data: bytes, engine: Optional[ocr.Engine] = None) -> Optional[date]:
    """The date printed on a snip, or None when it shows none that can be trusted.  The top strip first (a second or two), then all of it."""
    try:
        page = fund_snip._decode(data)
    except ValueError:
        return None
    engine = engine or ocr.rapidocr_engine()
    top = page[:max(1, int(page.shape[0] * 0.12))]
    for part, scale in ((top, 1.0), (top, 2.0), (page, 1.0)):
        words = sorted(engine(ocr._enlarge(part, scale)), key=lambda w: (w[1] + w[3], w[0]))
        day = date_in(" ".join(w[4] for w in words))
        if day:
            return day
    return None


# ---------------------------------------------------------------------------
# The day's snip, its reading and the analyst's corrections
# ---------------------------------------------------------------------------

def _entry(day: date, root: Optional[Path]) -> Optional[dict[str, Any]]:
    entry = _json(_dir(day, root) / "snip.json")
    ok = isinstance(entry, dict) and entry.get("type") in fund_snip.EXTENSION and re.fullmatch(r"[0-9a-f]{64}", str(entry.get("sha256")))
    return entry if ok and (_dir(day, root) / f"{entry['sha256']}.{fund_snip.EXTENSION[entry['type']]}").is_file() else None


@atomic.locked
def store(day: date, data: bytes, source: str = "", root: Optional[Path] = None) -> dict[str, Any]:
    """Keep the day's snip (judged by its first bytes), replacing an earlier one with its reading, corrections and ranking."""
    kind = next((k for k, magic in fund_snip.MAGIC.items() if data.startswith(magic)), None)
    source = " ".join(str(source or "").split())
    if not data:
        raise InputError("The file is empty. Choose the snip's image file again.")
    if len(data) > MAX_BYTES:
        raise InputError(f"The image is over the {MAX_BYTES // 1_048_576} MB limit. Save a smaller copy and upload that.")
    if kind is None:
        raise InputError("This is not a PNG or JPEG image. Save the snip as a PNG or JPEG and upload that.")
    if len(source) > MAX_SOURCE:
        raise InputError(f"The newspaper's name is over {MAX_SOURCE} characters.")
    folder = _dir(day, root)
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.iterdir():
        old.unlink(missing_ok=True)
    sha = hashlib.sha256(data).hexdigest()
    atomic.write_atomic(folder / f"{sha}.{fund_snip.EXTENSION[kind]}", data)
    entry = {"sha256": sha, "type": kind, "size": len(data), "source": source,
             "uploaded_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    atomic.write_atomic(folder / "snip.json", json.dumps(entry))
    return entry


def image(day: date, root: Optional[Path] = None) -> Optional[tuple[bytes, str]]:
    entry = _entry(day, root)
    return ((_dir(day, root) / f"{entry['sha256']}.{fund_snip.EXTENSION[entry['type']]}").read_bytes(), entry["type"]) if entry else None


@atomic.locked
def remove(day: date, root: Optional[Path] = None) -> bool:
    """Remove the day's snip, reading, corrections and ranking (the day leaves the history)."""
    folder = _dir(day, root)
    had = folder.is_dir() and any(folder.iterdir())
    for old in folder.glob("*") if folder.is_dir() else []:
        old.unlink(missing_ok=True)
    return had


def read(day: date, root: Optional[Path] = None, reader: Callable[[bytes], list[dict[str, Any]]] = read_page) -> None:
    """Read the stored snip (slow: OCR) and keep the reading beside it.  The corrections and any ranking start again."""
    found = image(day, root)
    if found is None:
        raise InputError("No snip has been uploaded for this day.")
    rows = reader(found[0])   # outside the lock: it takes about a minute
    sha = _entry(day, root)["sha256"]
    atomic.write_atomic(_dir(day, root) / f"{sha}.read.json", json.dumps(rows))
    (_dir(day, root) / f"{sha}.edits.json").unlink(missing_ok=True)
    for stale in ("ranking.pdf", "ranking.json"):
        (_dir(day, root) / stale).unlink(missing_ok=True)


def _edits(day: date, entry: dict[str, Any], root: Optional[Path]) -> dict[str, Any]:
    data = _json(_dir(day, root) / f"{entry['sha256']}.edits.json")
    data = data if isinstance(data, dict) else {}
    return {"fixes": data.get("fixes") or {}, "typed": data.get("typed") or [], "absent": data.get("absent") or []}


@atomic.locked
def set_edits(day: date, fixes: dict[str, Any], typed: list[dict[str, Any]], root: Optional[Path] = None,
              absent: Optional[list[dict[str, Any]]] = None) -> None:
    """Keep the analyst's corrections to cells (by row id: name, currency, rate, or ignore the row), the funds typed beside the
    snip, and the listed funds this day's paper does not carry (``absent``), which is kept for the day alone."""
    entry = _entry(day, root)
    if entry is None or not (_dir(day, root) / f"{entry['sha256']}.read.json").is_file():
        raise InputError("Read the snip before correcting it.")
    errors, clean_fixes, clean_typed, seen = [], {}, [], set()
    for rid, fix in (fixes or {}).items():
        if not str(rid).isdigit() or not isinstance(fix, dict):
            errors.append(f"row {rid!r} is not a row of the snip")
            continue
        one: dict[str, Any] = {}
        for k, v in fix.items():
            if k == "ignore":
                one["ignore"] = bool(v)
            elif k == "currency" and v in ("USD", "KES"):
                one[k] = v
            elif k == "name" and str(v).strip():
                one[k] = fund_snip._name(v, f"Row {rid}")
            elif k == "rate" and fund_snip._rate(v):
                one[k] = fund_snip._rate(v)
            else:
                errors.append(f"row {rid}: {k} {v!r} is not usable (a rate is a percentage above 0 and below 100)")
        clean_fixes[str(rid)] = one
    for t in typed or []:
        t = t if isinstance(t, dict) else {}
        fund, rate, cur = " ".join(str(t.get("fund", "")).split()), fund_snip._rate(t.get("rate", "")), t.get("currency")
        key = (match_key(fund), cur)
        if not fund or len(fund) > fund_snip.MAX_NAME:
            errors.append(f"a typed fund needs a name of 1 to {fund_snip.MAX_NAME} characters")
        elif cur not in ("USD", "KES"):
            errors.append(f"{fund}: the currency is USD or KES")
        elif rate is None:
            errors.append(f"{fund}: the rate must be a percentage above 0 and below 100")
        elif key in seen:
            errors.append(f"{fund} is typed twice")
        else:
            seen.add(key)
            clean_typed.append({"fund": fund, "rate": rate, "currency": cur})
    clean_absent, seen_absent = [], set()
    for a in absent or []:
        a = a if isinstance(a, dict) else {}
        fund, cur = " ".join(str(a.get("fund", "")).split()), a.get("currency")
        key = (match_key(fund), cur)
        if not fund or len(fund) > fund_snip.MAX_NAME:
            errors.append(f"a fund the paper does not carry needs a name of 1 to {fund_snip.MAX_NAME} characters")
        elif cur not in ("USD", "KES"):
            errors.append(f"{fund}: the currency is USD or KES")
        elif key not in seen_absent:
            seen_absent.add(key)
            clean_absent.append({"fund": fund, "currency": cur})
    if errors:
        raise InputError("\n".join(errors[:12]))
    atomic.write_atomic(_dir(day, root) / f"{entry['sha256']}.edits.json",
                        json.dumps({"fixes": clean_fixes, "typed": clean_typed, "absent": clean_absent}))


# ---------------------------------------------------------------------------
# What the page shows, and what generating keeps
# ---------------------------------------------------------------------------

def state(day: date, root: Optional[Path] = None) -> dict[str, Any]:
    """The day as the page shows it: rows by group (shilling funds on the list, funds to decide, USD), counts, typed rows and the ranking made."""
    settings, entry = fund_snip.read_settings(root), _entry(day, root)
    folder = _dir(day, root)
    out: dict[str, Any] = {"day": day.isoformat(), "image": entry, "read": False, "rows": [], "left_out": [], "ignored": [], "typed": [],
                           "unresolved": 0, "new": 0, "duplicates": [], "kes": 0, "usd": 0, "fixes": {}, "settings": settings,
                           "not_on_page": [], "absent": [],
                           "ranking": _json(folder / "ranking.json") if (folder / "ranking.pdf").is_file() else None}
    rows = _json(folder / f"{entry['sha256']}.read.json") if entry else None
    if not isinstance(rows, list):
        return out
    edits = _edits(day, entry, root)
    out["read"], out["fixes"] = True, edits["fixes"]
    seen: dict[tuple[str, str], dict[str, Any]] = {}
    for row in rows:
        fix = edits["fixes"].get(str(row["id"]), {})
        if fix.get("ignore"):
            out["ignored"].append({"id": row["id"], "name": row["name"]})
            continue
        row = {**row, **{k: fix[k] for k in ("name", "currency", "rate") if k in fix}}
        row["unresolved"] = [k for k in ("name", "currency", "rate") if not row.get(k)]
        listed = None
        if row["name"] and row["currency"] == "USD":
            group, listed = fund_snip.classify(row["name"], "USD", settings)
        elif row["name"] and row["currency"]:
            group, listed = fund_snip.classify(row["name"], "KES", settings)
        else:
            group = "pending"
        if group in ("excluded", "auto"):
            out["left_out"].append({"id": row["id"], "name": row["name"], "currency": row["currency"],
                                    "why": "by you" if group == "excluded" else "by its name"})
            continue
        row.update(group=group, list_name=listed, duplicate=False)
        key = (row["currency"], match_key(listed or row["name"])) if row["name"] and row["currency"] else None
        if key and key in seen:
            row["duplicate"], seen[key]["duplicate"] = True, True
        elif key:
            seen[key] = row
        out["rows"].append(row)
        out["unresolved"] += bool(row["unresolved"])
        out["new"] += group in ("new", "new_usd")
    page = {(r["currency"], match_key(r["list_name"] or r["name"])) for r in out["rows"] if r["name"] and r["currency"]}
    out["typed"] = [t for t in edits["typed"] if (t["currency"], match_key(t["fund"])) not in page]
    # The funds the list names that this day's page does not carry: not read, not typed, and not already answered for
    # with "not in today's paper". They only warn; the PDF is still made without them.
    answered = {(t["currency"], match_key(t["fund"])) for t in edits["typed"]} | {(a["currency"], match_key(a["fund"])) for a in edits["absent"]}
    out["absent"] = list(edits["absent"])
    out["not_on_page"] = [{"fund": n, "currency": cur}
                          for cur, names in (("KES", settings["include"]), ("USD", settings["include_usd"]))
                          for n in names if (cur, match_key(n)) not in page and (cur, match_key(n)) not in answered]
    out["duplicates"] = sorted({r["list_name"] or r["name"] for r in out["rows"] if r["duplicate"]})
    out["kes"] = sum(1 for r in out["rows"] if r["group"] in ("keep", "new")) + sum(1 for t in out["typed"] if t["currency"] == "KES")
    out["usd"] = sum(1 for r in out["rows"] if r["group"] in ("usd", "new_usd")) + sum(1 for t in out["typed"] if t["currency"] == "USD")
    return out


def _shown(name: str) -> str:
    """A fund's name as the sheet prints it: Cytonn's own fund carries its dial note."""
    return name if not mmf_ranking.is_cytonn(name) or "(" in name else name + CYTONN_SUFFIX


def funds_to_rank(day: date, root: Optional[Path] = None) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(shilling rows, USD rows) as {"fund", "rate"}: or InputError, listing what is still open."""
    s, errors = state(day, root), []
    if not s["read"]:
        errors.append("Read the snip first.")
    if s["unresolved"]:
        errors.append(f"{s['unresolved']} row{'s' if s['unresolved'] != 1 else ''} still have a cell that could not be read twice the same way; type it or ignore the row.")
    if s["duplicates"]:
        errors.append(f"{', '.join(s['duplicates'])} appear more than once; ignore the extra rows.")
    if s["new"]:
        errors.append(f"{s['new']} fund{'s are' if s['new'] != 1 else ' is'} not on the list; put each on the list or leave it out.")
    if errors:
        raise InputError("\n".join(errors))
    kes = [{"fund": _shown(r["list_name"] or r["name"]), "rate": r["rate"]} for r in s["rows"] if r["group"] == "keep"]
    kes += [{"fund": _shown(t["fund"]), "rate": t["rate"]} for t in s["typed"] if t["currency"] == "KES"]
    usd = [{"fund": _shown(r["list_name"] or r["name"]), "rate": r["rate"]} for r in s["rows"] if r["group"] == "usd"]
    usd += [{"fund": _shown(t["fund"]), "rate": t["rate"]} for t in s["typed"] if t["currency"] == "USD"]
    return kes, usd


@atomic.locked
def generate(day: date, root: Optional[Path] = None) -> dict[str, Any]:
    """Make the day's PDF from the corrected reading and keep it (replacing an earlier one).  InputError, in words, when it cannot be made."""
    kes, usd = funds_to_rank(day, root)
    try:
        pdf = mmf_ranking.render_pdf(kes, usd, day)
    except mmf_ranking.RankingError as exc:
        raise InputError(str(exc)) from None
    folder, entry = _dir(day, root), _entry(day, root)
    summary = {"published": day.isoformat(), "source": entry.get("source", ""), "image_sha256": entry["sha256"], "shilling": len(kes), "usd": len(usd),
               "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
               "cytonn": next((r[2] for r in mmf_ranking.rank(mmf_ranking.to_funds(kes, "KES")) if mmf_ranking.is_cytonn(r[1])), None)}
    atomic.write_atomic(folder / "ranking.pdf", pdf)
    atomic.write_atomic(folder / "ranking.json", json.dumps(summary))
    return summary


def pdf(day: date, root: Optional[Path] = None) -> Optional[bytes]:
    path = _dir(day, root) / "ranking.pdf"
    return path.read_bytes() if path.is_file() else None


def history(root: Optional[Path] = None) -> list[dict[str, Any]]:
    """The days that have a ranking, newest first."""
    base, out = _base(root), []
    for folder in sorted(base.iterdir(), reverse=True) if base.is_dir() else []:
        summary = _json(folder / "ranking.json")
        if _DAY.fullmatch(folder.name) and isinstance(summary, dict) and (folder / "ranking.pdf").is_file():
            out.append({"day": folder.name, **{k: summary.get(k) for k in ("source", "shilling", "usd", "cytonn", "generated_at")}})
    return out
