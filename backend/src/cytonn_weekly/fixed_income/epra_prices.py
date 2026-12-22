from __future__ import annotations

import hashlib
import html
import io
import json
import re
from datetime import date
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import urljoin

from cytonn_weekly.common import atomic
from cytonn_weekly.common.http import http_get
from cytonn_weekly.weekly.nse_price_list import Word, rapidocr_engine

SOURCE_NAME = "EPRA maximum retail pump prices"
SITE = "https://www.epra.go.ke/"
PRODUCTS = ("super_petrol", "diesel", "kerosene")   # the column order of every table in the release
DPI = 200   # read correctly on the six releases of July to December 2026

Getter = Callable[[str], bytes]
Page = Callable[[int], list[Word]]


def cycle_end(start: date) -> date:
    return date(start.year + start.month // 12, start.month % 12 + 1, 14)


def previous_cycle(start: date) -> date:
    return date(start.year - (start.month == 1), (start.month - 2) % 12 + 1, 15)


def page_url(start: date) -> str:
    """The release's own page: EPRA names every one the same way (checked May to December 2026)."""
    end = cycle_end(start)
    return f"{SITE}maximum-retail-petroleum-prices-kenya-period-15th-{start:%B-%Y}-14th-{end:%B-%Y}".lower()


def _compact(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())   # the OCR drops spaces at random


def _middle(w: Word) -> float:
    return (w[1] + w[3]) / 2


def _on_row(words: list[Word], at: Word, pattern: str) -> list[str]:
    """The figures to the right of ``at`` on its own line, left to right."""
    near = (at[3] - at[1]) * 0.6
    return [w[4].strip() for w in sorted(words) if w[0] > at[0] and abs(_middle(w) - _middle(at)) < near
            and re.fullmatch(pattern, w[4].strip())]


def _prices(words: list[Word], label: str) -> Optional[dict[str, float]]:
    """The three prices beside the first line that starts with ``label`` and holds exactly three."""
    for w in words:
        if _compact(w[4]).startswith(label):
            row = _on_row(words, w, r"\d{2,3}\.\d{2}")
            if len(row) == 3:
                return dict(zip(PRODUCTS, map(float, row)))
    return None


def _landed_costs(words: list[Word]) -> Optional[dict[str, list[float]]]:
    """Table 1's landed costs, {product: [month before, month]} in USD per cubic metre; None if there is no table or any row
    of it does not agree with the percentage change printed beside it, which a misread figure would not."""
    title = next((w for w in words if "summaryoflandedcosts" in _compact(w[4])), None)
    if title is None:
        return None
    below = [w for w in words if w[1] > title[3]]
    labels = [next((w[1] for w in below if _compact(w[4]).startswith(p)), None) for p in ("superpetrol", "diesel", "kerosene")]
    if None in labels or labels != sorted(labels):
        return None
    changes = [w for w in sorted(below, key=_middle) if re.fullmatch(r"[+\-−]?\d+\.\d+%", w[4].strip())]
    if len(changes) != 3:
        return None
    out = {}
    for product, change in zip(PRODUCTS, changes):
        near = (change[3] - change[1]) * 0.6
        money = [float(w[4].strip().replace(",", "")) for w in sorted(below) if w[2] <= change[0]
                 and abs(_middle(w) - _middle(change)) < near and re.fullmatch(r"\d[\d,]*\.\d{2}", w[4].strip())]
        if len(money) != 2 or not money[0]:
            return None
        printed = change[4].strip().rstrip("%").replace("−", "-")
        worked = (money[1] / money[0] - 1) * 100
        if abs(abs(worked) - abs(float(printed))) > 0.0101 or (printed[0] in "+-" and (printed[0] == "-") != (worked < 0)):
            return None
        out[product] = money
    return out


def parse_release(page: Page, count: int, start: date) -> dict[str, Any]:
    """The Nairobi prices of one release, each read in two places (the towns' table, Annex I, and the breakdown of Nairobi's
    costs, the last Annex), and the landed costs on its first page.  Raises ValueError if it is another cycle's release or
    either place cannot be read: a price is never taken from one reading alone."""
    landed = _landed_costs(page(0))
    towns = None
    for n in range(1, count):
        words = page(n)
        towns = _prices(words, "nairobi")
        if towns is not None:
            break
    if towns is None:
        raise ValueError("no Nairobi row with three prices was found in the table of towns")
    if f"15th{start:%B%Y}".lower() not in _compact(" ".join(w[4] for w in words)):
        raise ValueError(f"the table of towns is not headed with the cycle from 15 {start:%B %Y}")
    costs = next((found for m in range(count - 1, n, -1) if (found := _prices(page(m), "retailpricesinnairobi"))), None)
    if costs is None:
        raise ValueError("the breakdown of Nairobi's retail prices could not be read")
    return {"prices": {p: [towns[p], costs[p]] for p in PRODUCTS}, "landed": landed}


def _read_pdf(data: bytes, start: date) -> dict[str, Any]:
    import numpy as np
    import pdfplumber

    engine = rapidocr_engine()
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        def page(n: int) -> list[Word]:
            return engine(np.array(pdf.pages[n].to_image(resolution=DPI).original.convert("RGB"))[:, :, ::-1].copy())

        return parse_release(page, len(pdf.pages), start)


def fetch_release(start: date, folder: Optional[Path], get: Getter = http_get,
                  read: Callable[[bytes, date], dict[str, Any]] = _read_pdf) -> dict[str, Any]:
    """One cycle's release: its page, the PDF attached to it, and what the PDF prints.  A reading takes about half a minute,
    so it is kept per PDF."""
    url = page_url(start)
    links = re.findall(r'href="([^"]+\.pdf)"', get(url).decode("utf-8", errors="replace"), flags=re.I)
    # The page's menu links other PDFs; the release's own name always holds one of these words.
    links = [urljoin(url, html.unescape(x)) for x in dict.fromkeys(links) if re.search(r"press|petrol|fuel|price", x.rsplit("/", 1)[-1], re.I)]
    if len(links) != 1:
        raise LookupError(f"{len(links)} press release PDFs are attached to {url}; one was expected")
    data = get(links[0])
    if folder is None:
        found = read(data, start)
    else:
        path = Path(folder) / "epra" / f"{hashlib.sha256(data).hexdigest()}.json"
        with atomic.key_lock(str(path)):
            if path.is_file():
                found = json.loads(path.read_text(encoding="utf-8"))
            else:
                found = read(data, start)
                path.parent.mkdir(parents=True, exist_ok=True)
                atomic.write_atomic(path, json.dumps(found))
    return {**found, "start": start, "end": cycle_end(start), "url": url, "pdf_url": links[0]}


def fetch_prices(start: date, folder: Optional[Path], get: Getter = http_get,
                 read: Callable[[bytes, date], dict[str, Any]] = _read_pdf) -> dict[str, Any]:
    """The cycle's release and the one before it, for the change; ``previous`` is None, with why, if that one cannot be read."""
    out = {**fetch_release(start, folder, get, read), "previous": None, "previous_problem": ""}
    try:
        out["previous"] = fetch_release(previous_cycle(start), folder, get, read)
    except Exception as exc:  # noqa: BLE001 - this cycle's prices still stand without the comparison
        out["previous_problem"] = " ".join(str(exc).split())
    return out
