"""Brent crude, for the weekly's inflation drivers: the close on the report's Friday and the change since the last month-end.

The published issue prints "Brent crude USD 96.2 per barrel on 27 Nov, down 15.2% from 30 Oct" (#47.2026): the last close of the week
against the last close of the month before (a month-to-date move).  The series is Yahoo Finance's front-month Brent futures
(BZ=F), the same service the Digital Payments prices come from; the figure of the issue may be read from another quote
service, so the two can differ by a few cents and the part says where its figures were read.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Callable, Optional

TICKER = "BZ=F"
SOURCE_NAME = "Yahoo Finance, Brent crude oil futures (BZ=F)"

History = Callable[[date, date], list[tuple[date, float]]]   # [start, end) -> (day, close), oldest first


def _yahoo_history(start: date, end: date) -> list[tuple[date, float]]:
    import yfinance as yf   # imported here: the section builds without it when Brent is not asked for

    hist = yf.Ticker(TICKER).history(start=start.isoformat(), end=end.isoformat(), auto_adjust=False)
    if hist is None or hist.empty:
        raise LookupError(f"Yahoo Finance returned no {TICKER} prices from {start} to {end}")
    hist = hist.dropna(subset=["Close"])
    return [(ts.date(), float(close)) for ts, close in zip(hist.index, hist["Close"])]


def fetch_brent(friday: date, history: Optional[History] = None) -> dict[str, Any]:
    """The last close on or before ``friday`` and the last close of the month before it.

    Raises LookupError when either is missing.  ``history`` replaces the Yahoo call (tests).
    """
    month_start = friday.replace(day=1)
    rows = (history or _yahoo_history)(month_start - timedelta(days=10), friday + timedelta(days=1))
    now = [r for r in rows if month_start <= r[0] <= friday]
    base = [r for r in rows if r[0] < month_start]
    if not now:
        raise LookupError(f"no {TICKER} close from {month_start} to {friday}")
    if not base:
        raise LookupError(f"no {TICKER} close in the days before {month_start}, so there is no month-end to compare with")
    (day, close), (base_day, base_close) = now[-1], base[-1]
    return {"ticker": TICKER, "source": SOURCE_NAME, "close": close, "close_date": day.isoformat(),
            "base_close": base_close, "base_date": base_day.isoformat()}
