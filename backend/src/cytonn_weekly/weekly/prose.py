"""Small helpers the weekly section builders share: figures for a paragraph, source wording, safe fetches.

Wording rules read from the published issues (#38.2026 and the Q3'2026 review's weekly
paragraphs): percentages and bps to 1 dp, "Kshs" for shillings, "Kshs X.X bn", "USD X.X mn";
prose states a move's size and names its direction in words ("decreased by 0.9 bps"), while
tables print negatives in brackets.
"""

from __future__ import annotations

from typing import Any, Callable, Optional, TypeVar

from cytonn_weekly.common.computed import ANALYST, OCR, SOURCE, Expr, a_figure, an_input
from cytonn_weekly.common.run_events import Observer, fetch_source

T = TypeVar("T")


class Figures:
    """The figures of one computed paragraph, collected as the sentence is built."""

    def __init__(self) -> None:
        self.items: list[dict[str, Any]] = []

    def add(self, key: str, label: str, fmt: str, decimals: int, inputs: dict[str, dict[str, Any]],
            expr: Optional[Expr] = None, *, in_text: bool = True, note: str = "", flag: str = "") -> str:
        """Record one figure and return its display string for the sentence."""
        fig = a_figure(key, label, fmt, decimals, inputs, expr, in_text=in_text, note=note)
        if flag:
            fig["flag"] = flag
        self.items.append(fig)
        return fig["display"]

    def hide(self, key: str) -> None:
        """A figure that is worked out and checked but not printed (an unchanged yield's 0.0 bps)."""
        next(f for f in self.items if f["key"] == key)["in_text"] = False

    def value(self, key: str) -> float:
        return next(f["value"] for f in self.items if f["key"] == key)


def published(value: Any, source: str, *, second: Optional[dict[str, Any]] = None,
              decimals: Optional[int] = None) -> dict[str, Any]:
    """An input read from a published document."""
    return an_input(value, SOURCE, source, second=second, decimals=decimals)


def typed_source(cell: Any, workbook: str) -> str:
    """Where a typed value was read: a workbook cell, or the weekly analyst inputs form (weekly/analyst.py)."""
    return getattr(cell, "source", None) or f"analyst input from {workbook} {cell.ref}"


def typed(cell: Any, workbook: str, *, scale: float = 1.0, second: Optional[dict[str, Any]] = None,
          decimals: Optional[int] = None) -> dict[str, Any]:
    """An input an analyst typed: "analyst input from <workbook> <sheet>!<cell>", or "... typed on the weekly form".

    A value typed on the form carries the uploaded workbook's cell when the two differ; that cell
    is then the input's second reading, so the difference is a "sources disagree" flag.
    """
    value = cell.number * scale if cell.number is not None else cell.value
    if getattr(cell, "source", None) is not None and hasattr(cell, "other"):   # a Typed; a Reading keeps the second reading it is given
        second, decimals = typed_second(getattr(cell, "other", None), workbook, scale), None
    out = an_input(value, ANALYST, typed_source(cell, workbook), second=second, decimals=decimals)
    if getattr(cell, "fetched", ""):
        out["check_against"] = f"{cell.fetched}'s own page"
    return out


def scanned(value: Any, source: str, *, second: Optional[dict[str, Any]] = None,
            decimals: Optional[int] = None, check: str = "") -> dict[str, Any]:
    """An input read by OCR; it needs ``second`` to be anything but flagged.

    ``check`` says what a reviewer should compare it with when it is the only reading; the flag quotes it.
    """
    out = an_input(value, OCR, source, second=second, decimals=decimals)
    if check:
        out["check"] = check
    return out


def second_reading(value: Any, source: str, origin: str = SOURCE) -> dict[str, Any]:
    return {"value": value, "source": source, "origin": origin}


def typed_second(cell: Any, workbook: str, scale: float = 1.0) -> Optional[dict[str, Any]]:
    if cell is None or cell.number is None:
        return None
    return second_reading(cell.number * scale, typed_source(cell, workbook), ANALYST)


def direction(change: float, up: str, down: str, flat: str = "remained unchanged") -> str:
    return up if change > 0 else down if change < 0 else flat


def try_fetch(on_event: Optional[Observer], label: str, fetch: Callable[..., T], *args: Any,
              problems: Optional[list[str]] = None) -> Optional[T]:
    """One named fetch that must not fail the draft: None, with the reason recorded, if it raises."""
    try:
        return fetch_source(on_event, label, fetch, *args)
    except Exception as exc:  # noqa: BLE001 - a source being down becomes a named unavailable part
        if problems is not None:
            problems.append(f"{label}: {type(exc).__name__}: {' '.join(str(exc).split())}"[:300])
        return None


def fetch_week_bulletin(fetch: Callable[[Any], T], week: Any) -> T:
    """The CBK bulletin for the week: the issue of its Friday, or, when that was a holiday, the one dated the as-at day."""
    first: Optional[LookupError] = None
    for day in week.report_dates:
        try:
            return fetch(day)
        except LookupError as exc:
            first = first or exc
    raise first


_ORDINALS = ["", "first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth", "eleventh",
             "twelfth", "thirteenth", "fourteenth", "fifteenth", "sixteenth", "seventeenth", "eighteenth", "nineteenth"]
_TENS = {20: "twentieth", 30: "thirtieth", 40: "fortieth", 50: "fiftieth", 60: "sixtieth", 70: "seventieth", 80: "eightieth",
         90: "ninetieth"}
_TENS_STEM = {20: "twenty", 30: "thirty", 40: "forty", 50: "fifty", 60: "sixty", 70: "seventy", 80: "eighty", 90: "ninety"}


def ordinal_word(n: int) -> str:
    """1 -> "first", 16 -> "sixteenth", 21 -> "twenty-first"; 100 and over are written "100th"."""
    if 0 < n < 20:
        return _ORDINALS[n]
    if n in _TENS:
        return _TENS[n]
    if 20 < n < 100:
        return f"{_TENS_STEM[n // 10 * 10]}-{_ORDINALS[n % 10]}"
    return f"{n}th"


def join_names(names: list[str]) -> str:
    if len(names) <= 1:
        return "".join(names)
    return ", ".join(names[:-1]) + " and " + names[-1]


# A figure CBK publishes that came from another source: (figure, source used, why not CBK, link) -> the days.
Fallbacks = dict[tuple[str, str, str, Optional[str]], set]


def note_fallback(log: Fallbacks, figure: str, source: str, day: Any, reason: str, link: Optional[str] = None) -> None:
    log.setdefault((figure, source, reason, link), set()).add(day)


def source_notice(figure: str, source: str, text: str, *, level: str = "info", link: Optional[str] = None,
                  days: Optional[list[Any]] = None) -> dict[str, Any]:
    """A notice telling the analyst where a figure came from, in the shape of the bulletin's notices (``kind`` "source")."""
    return {"kind": "source", "level": level, "figure": figure, "source": source, "link": link,
            "days": [d.isoformat() for d in days or []], "location": figure, "reason": text, "issue_date": None, "sha256": "",
            "text": text}


def fallback_notices(log: Fallbacks) -> list[dict[str, Any]]:
    """One info notice per figure, source and reason, naming every day it covers."""
    out = []
    for (figure, source, reason, link), days in log.items():
        days = sorted(days)
        when = join_names([f"{d:%A} {d.day} {d:%b}" for d in days])
        why = reason.replace("that day", "those days") if len(days) > 1 else reason
        out.append(source_notice(figure, source, f"{figure} for {when} came from the {source}. {why}", link=link, days=days))
    return out
