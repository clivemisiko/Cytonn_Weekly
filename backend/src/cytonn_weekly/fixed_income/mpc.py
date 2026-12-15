from __future__ import annotations

import io
import re
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any, Optional

import pdfplumber

from cytonn_weekly.common.http import http_get
from cytonn_weekly.weekly.cbk_bulletin import Getter, iter_media_urls, link_date

SOURCE_NAME = "CBK MPC press releases"
SEARCH = "MPC Press Release"
# ponytail: two pages (200 uploads) reach back past 2019; raise it if CBK re-uploads its whole archive again
_MAX_PAGES = 2
PREVIOUS_DAYS = 100   # the Committee meets about every two months; the meeting before is looked for this far back

# How CBK has worded the decision from February 2024 to December 2026: "maintain/retain the Central Bank Rate (CBR) at X percent",
# "lower the Central Bank Rate (CBR) by N basis points to X percent from Y percent", "... from Y percent to X percent", "... to X percent".
_RATE = r"(\d+(?:\.\d+)?) ?percent"
_DECISION = re.compile(
    r"\b(maintain|retain|lower|reduce|raise|increase) the Central Bank Rate \(CBR\)(?: by (\d+(?:\.\d+)?) basis points)?"
    rf"(?: from {_RATE})? (?:at|to) {_RATE}(?: from {_RATE})?", re.I)
_MET = re.compile(r"\b(?:met|held) on ([A-Z][a-z]+ \d{1,2}, \d{4})")
_CONCLUDED = re.compile(r"\b(?:Committee|MPC) (?:therefore )?concluded that (.+?)\.(?= [A-Z]|$)")
_NEXT = re.compile(r"Committee will meet again in ([A-Z][a-z]+ \d{4})")
_OTHER_MEASURE = re.compile(r"\bMPC approved\b|\bCommittee also approved\b|Cash Reserve Ratio \(CRR\) by", re.I)
_HOLD = ("maintain", "retain")
_CUT = ("lower", "reduce")


def parse_release(text: str) -> dict[str, Any]:
    """The decision in one MPC press release.  Raises ValueError for a text that does not state one, or states two."""
    flat = " ".join(text.split())
    met = _MET.search(flat)
    if met is None:
        raise ValueError("it does not say when the Committee met")
    found = {(m[1].lower(), m[2], m[3] or m[5], m[4]) for m in _DECISION.finditer(flat)}
    if len(found) != 1:
        raise ValueError(f"it states {len(found)} decisions on the Central Bank Rate where one was expected")
    verb, bps, before, rate = found.pop()
    decision = "hold" if verb in _HOLD else "cut" if verb in _CUT else "rise"
    now = Decimal(rate)
    was = Decimal(before) if before else None
    if was is None and bps:
        was = now + Decimal(bps) / 100 * (1 if decision == "cut" else -1)
    if was is not None and ((decision == "cut") != (now < was) or decision == "hold" or bps and abs(now - was) * 100 != Decimal(bps)):
        raise ValueError(f"its figures do not agree with each other ({met[1]}: {verb}, {before} to {rate}, {bps} basis points)")
    concluded, following = _CONCLUDED.search(flat), _NEXT.search(flat)
    return {"meeting": datetime.strptime(met[1], "%B %d, %Y").date(), "decision": decision, "rate": float(now),
            "previous_rate": float(was) if was is not None else None,
            "conclusion": concluded[1] if concluded else None, "next_meeting": following[1] if following else None,
            "other_measures": bool(_OTHER_MEASURE.search(flat))}


def _pdf_text(data: bytes) -> str:
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        return "\n".join(p.extract_text() or "" for p in pdf.pages)


def _is_release(url: str) -> bool:
    name = url.rsplit("/", 1)[-1].lower()
    return name.endswith(".pdf") and "mpc-press-release" in name.replace("_", "-").replace(" ", "-")


def _possible_date(url: str, start: date, end: date) -> Optional[date]:
    """The day in ``start``..``end`` a file name may mean, allowing its year to be one out: CBK's "Meeting of June 9 2025" file is
    the release of 9 June 2026.  The date printed inside the file decides."""
    named = link_date(url)
    for year in sorted({start.year, end.year}, reverse=True) if named else ():
        try:
            day = named.replace(year=year)
        except ValueError:   # 29 February in another year
            continue
        if start <= day <= end and abs(year - named.year) <= 1:
            return day
    return None


def _newest_between(links: list[str], start: date, end: date, get: Getter) -> tuple[Optional[dict[str, Any]], list[str]]:
    """The release of the latest meeting from ``start`` to ``end`` (the newest upload of it), and the files that could not be read."""
    dated = [(day, url) for url in links if (day := _possible_date(url, start, end))]
    unread: list[str] = []
    for _, url in sorted(dated, key=lambda d: d[0], reverse=True):   # stable: the newest upload of a date stays first
        try:
            release = parse_release(_pdf_text(get(url)))
        except Exception as exc:  # noqa: BLE001 - one unreadable file must not hide another copy of the same release
            unread.append(f"{url.rsplit('/', 1)[-1]} ({type(exc).__name__}: {exc})")
            continue
        if start <= release["meeting"] <= end:
            return {**release, "url": url}, unread
    return None, unread


def fetch_decision(start: date, end: date, get: Getter = http_get) -> dict[str, Any]:
    """{"release": the MPC decision taken from ``start`` to ``end`` or None, "previous": the meeting before it or None, "unread":
    the files of the week that could not be read}.  In a week with no meeting only the listing is fetched."""
    links = [u for u in iter_media_urls(get, _MAX_PAGES, SEARCH) if _is_release(u)]
    if not links:
        raise LookupError("CBK's media library lists no MPC press release")
    release, unread = _newest_between(links, start, end, get)
    previous = None
    if release is not None:
        previous, _ = _newest_between(links, release["meeting"] - timedelta(days=PREVIOUS_DAYS), release["meeting"] - timedelta(days=1), get)
    return {"release": release, "previous": previous, "unread": [] if release is not None else unread}
