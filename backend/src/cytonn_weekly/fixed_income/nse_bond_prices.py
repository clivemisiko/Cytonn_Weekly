from __future__ import annotations

import hashlib
import json
import re
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Callable, Optional

from cytonn_weekly.common import atomic
from cytonn_weekly.common.http import NotFound, http_get_pdf
from cytonn_weekly.weekly import nse_price_list

SOURCE_NAME = "NSE daily Bond Prices (OCR)"
BASE = "https://www.nse.co.ke/wp-content/uploads"
DAYS_BACK = 6          # calendar days before a maturity searched for a second file
_BOND = re.compile(r"((?:FXD|IFB|SDB)\s?\d+\s?/\s?\d{4}\s?/\s?\d{1,3})", re.I)
_AMOUNT = re.compile(r"^\d[\d,.\s]*[.,]\s?\d{2}$")
Word = nse_price_list.Word


def url(day: date) -> str:
    return f"{BASE}/BondPrices_{day.strftime('%d-%b-%Y').upper()}.pdf"


def bond_key(text: str) -> str:
    return re.sub(r"\s", "", text).upper()


def amount_of(token: str) -> Optional[float]:
    """An outstanding value as OCR prints it ("16,631.48", "16.631.48", "16,.631.48"): the last two digits are the decimals."""
    token = token.strip()
    if not _AMOUNT.match(token):
        return None
    digits = re.sub(r"\D", "", token)
    if len(digits) < 6:
        return None
    return int(digits) / 100


def rows_of(words: list[Word]) -> list[list[Word]]:
    if not words:
        return []
    height = sorted(w[3] - w[1] for w in words)[len(words) // 2]
    out: list[list[Word]] = []
    for w in sorted(words, key=lambda w: (w[1] + w[3]) / 2):
        centre = (w[1] + w[3]) / 2
        if out and abs(centre - out[-1][0]) <= height * 0.6:
            out[-1][1].append(w)
        else:
            out.append((centre, [w]))
    return [sorted(ws, key=lambda w: w[0]) for _, ws in out]


def parse_rows(words: list[Word]) -> dict[str, float]:
    """Each bond on the page to its outstanding value (KES mn): the first amount-shaped cell to the right of its name."""
    found: dict[str, float] = {}
    for row in rows_of(words):
        for n, word in enumerate(row):
            m = _BOND.search(word[4])
            if not m:
                continue
            for cell in row[n + 1:]:
                value = amount_of(cell[4])
                if value is not None:
                    found.setdefault(bond_key(m.group(1)), value)
                    break
            break
    return found


DPIS = (300, 400)      # the page is read at each; OCR digit errors differ between renderings (6 read as 5 at 300)


def read_pdf(pdf_bytes: bytes, engine: Optional[nse_price_list.Engine] = None) -> dict[str, list[float]]:
    """Each bond to its outstanding values, one per rendering that found its row."""
    import io

    import numpy as np
    import pdfplumber

    engine = engine or nse_price_list.rapidocr_engine()
    found: dict[str, list[float]] = {}
    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        for dpi in DPIS:
            seen: dict[str, float] = {}
            for page in pdf.pages:
                image = np.array(page.to_image(resolution=dpi).original.convert("RGB"))[:, :, ::-1].copy()
                for key, value in parse_rows(engine(image)).items():
                    seen.setdefault(key, value)
            for key, value in seen.items():
                found.setdefault(key, []).append(value)
    return found


def table_for(day: date, cache_dir: Optional[Path], get: Callable[[str], bytes] = http_get_pdf,
              engine: Optional[nse_price_list.Engine] = None) -> Optional[dict[str, Any]]:
    """That day's table {"day", "sha256", "bonds": {name: [mn, ...]}}, or None when NSE has no file for it."""
    cache = cache_dir / f"nse_bond_prices_{day.isoformat()}.json" if cache_dir else None
    if cache and cache.exists():
        try:
            return json.loads(cache.read_text(encoding="utf-8"))
        except ValueError:
            pass
    try:
        pdf = get(url(day))
    except (NotFound, LookupError):
        return None
    table = {"day": day.isoformat(), "sha256": hashlib.sha256(pdf).hexdigest(), "bonds": read_pdf(pdf, engine)}
    if cache:
        cache_dir.mkdir(parents=True, exist_ok=True)
        atomic.write_atomic(cache, json.dumps(table))
    return table


def outstanding_at(maturity: date, bond: str, cache_dir: Optional[Path], get: Callable[[str], bytes] = http_get_pdf,
                   engine: Optional[nse_price_list.Engine] = None) -> Optional[dict[str, Any]]:
    """The bond's outstanding value (KES mn) from NSE's Bond Prices, the maturity day's file first.

    {"kes_m", "day", "sha256", "readings"}: ``kes_m`` is set only when every rendering of the page that found the row
    gives the same figure and there are at least two; otherwise it is None and ``readings`` holds what was read, so
    the log can show it and ask.  None when no file lists the bond.
    """
    want = bond_key(bond)
    for back in range(DAYS_BACK + 1):
        day = maturity - timedelta(days=back)
        if day.weekday() >= 5:
            continue
        table = table_for(day, cache_dir, get, engine)
        readings = (table or {}).get("bonds", {}).get(want)
        if readings:
            agreed = len(readings) >= 2 and len(set(readings)) == 1
            return {"kes_m": readings[0] if agreed else None, "day": table["day"], "sha256": table["sha256"],
                    "readings": readings}
    return None
