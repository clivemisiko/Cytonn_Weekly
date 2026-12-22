from __future__ import annotations

import re
from datetime import date

from cytonn_weekly.weekly.week import day_text

# The engine words its messages for the main tool's screens ("on the start screen", "mark fix needed"), and some carry a
# Python class name or a field name.  Here they are said the way this chat works.  Only the wording changes, never a figure.
_SWAPS = [(re.compile(p), r) for p, r in (
    (r"\b[A-Z]\w*(?:Error|Exception): ", ""),
    (r" This stops the chart from being drawn\.", ""),
    (r"Accept to publish the section without it, or mark fix needed to hold the section until it is supplied",
     "Say “keep” to go ahead without it, or “needs fixing” to hold the section until it is in"),
    (r"Unblocked by: ", "To fill it in: "),
    (r"[Uu]nder \"(?:This week's inputs|Weekly analyst inputs)\" on the start screen", "here in the chat"),
    (r"[Uu]nder \"(?:This week's inputs|Weekly analyst inputs)\"", "here in the chat"),
    (r"^Weekly analyst inputs: ", "Your inputs: "),
    (r"\bon the start screen\b", "here in the chat"),
    (r"(\d+) points are too few for a chart \(at least (\d+)\)", r"I have \1 of the \2 or more earlier figures this chart needs"),
    (r"\band draft again\b", "and say “redraft”"),
    (r"\bthen draft again\b", "then say “redraft”"),
    (r"\bThen draft again\b", "Then say “redraft”"),
    (r"^(CBK .+?) \(history store\), [\w.]+$", r"\1, earlier weeks kept here"),
    (r"\b\w+ is (-?[\d.,]*\d) in (.+?) but (-?[\d.,]*\d) in (.+?); a human call is needed on which to use",
     r"\2 says \1, but \4 says \3. Please decide which is right"),
    (r"a human call is needed on which to use", "please decide which is right"),
    (r"analyst input typed on the weekly form", "the figure typed here"),
    (r"analyst input from Fixed income workbook", "the fixed income workbook"),
    (r"analyst input from Equities workbook", "the equities workbook"),
)]
_DAY = re.compile(r"(?<![\w/.-])\d{4}-\d{2}-\d{2}(?![\w/-]|\.\w)")   # never inside a file name or an address


def _day(m: re.Match[str]) -> str:
    try:
        return day_text(date.fromisoformat(m.group()))
    except ValueError:
        return m.group()


def plain(text: str) -> str:
    for pattern, new in _SWAPS:
        text = pattern.sub(new, text)
    return _DAY.sub(_day, text)
