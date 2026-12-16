"""Report text as the team writes it: no dash punctuation, no citation markers, no links.

The published issues never use an em dash (—), an en dash (–) or a spaced hyphen as punctuation, and they print no
"[1]" source markers or source links in the narrative.  Drafted text keeps its markdown links inside the tool (the
review screens show where each fact came from), but every Word export and every freshly drafted paragraph goes
through these helpers first, in every section.
"""

from __future__ import annotations

import re

DASHES = {"\u2013", "\u2014"}

# A dash between two figures is a range ("2025–2026", "10—12"): it becomes a plain hyphen.
_RANGE = re.compile(r"(?<=\d)\s*[\u2013\u2014]\s*(?=\d)")
# Any other em or en dash, or a hyphen (or double hyphen) with a space on both sides, is punctuation: a comma.
_DASH = re.compile(r"[ \t]*[\u2013\u2014]+[ \t]*|(?<=\S)[ \t]+-{1,2}[ \t]+(?=\S)")
_DOUBLE = re.compile(r",(\s*,)+")
_BEFORE_STOP = re.compile(r",\s*([.;:!?)])")
_AFTER_OPEN = re.compile(r"([(])\s*,\s*")
_LINE_START = re.compile(r"(^|\n)[ \t]*,[ \t]*")
_LINE_END = re.compile(r"[ \t]*,[ \t]*(?=\n|$)")

# Markdown links ([phrase](url), including snip:<id>), footnote markers and bare web addresses.
_MD_LINK = re.compile(r"\[([^\]]+)\]\(((?:https?://|snip:)[^)\s]+)\)")
_MARKER = re.compile(r"[ \t]*\[\d+\]")
_BARE_URL = re.compile(r"[ \t]*\(?https?://[^\s<>\")]*[^\s<>\").,;:!?]\)?")


def no_dashes(text: str, edges: bool = True) -> str:
    """``text`` with dash punctuation replaced as an analyst would: a comma, or a hyphen in a figure range.

    Hyphens inside words ("AI-tool", "year-on-year") and negative figures ("-5.0%") are left alone.  A dash that ended
    up beside other punctuation (", ," or ", .") is tidied, and nothing else in the wording changes.  ``edges`` False
    keeps a comma at the very start or end of the text: a Word run is only part of its paragraph."""
    if not text:
        return text
    out = _RANGE.sub("-", text)
    out = _DASH.sub(", ", out)
    out = _DOUBLE.sub(",", out)
    out = _BEFORE_STOP.sub(r"\1", out)
    out = _AFTER_OPEN.sub(r"\1", out)
    if edges:
        out = _LINE_START.sub(r"\1", out)
        out = _LINE_END.sub("", out)
    return out


def scrub_dashes(doc) -> None:
    """Replace dash punctuation in every body paragraph of a python-docx Document, run by run (formatting kept).

    Tables are left alone: a lone "-" or "—" there is an empty figure, not punctuation."""
    for para in doc.paragraphs:
        for run in para.runs:
            if run.text and (DASHES & set(run.text) or " -" in run.text):
                run.text = no_dashes(run.text, edges=False)


def report_text(text: str, numbers: bool = False) -> str:
    """Text ready to print in the report: links reduced to their phrase, "[n]" markers and web addresses removed,
    dash punctuation replaced (see ``no_dashes``) and, with ``numbers``, figures in house style (``house_numbers``;
    for drafted prose only, never the tool's own worked-out sentences)."""
    if not text:
        return text or ""
    out = _MD_LINK.sub(r"\1", text)
    out = _MARKER.sub("", out)
    out = _BARE_URL.sub("", out)
    out = re.sub(r"[ \t]+([.,;:])", r"\1", out)
    out = no_dashes(out)
    return house_numbers(out) if numbers else out


# ---------------------------------------------------------------------------
# House number style (Clive, 16 Dec 2026): mn and bn, USD and Kshs, one decimal place, percentages included
# ---------------------------------------------------------------------------

_NUMBER = r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?"
# Web addresses and the address half of a markdown link are never touched (a "%20" there is not a percentage).
_PROTECTED = re.compile(r"\]\([^)\s]*\)|https?://[^\s<>\")]+|snip:\S+")
_PER_CENT = re.compile(rf"(?<![\w.,])({_NUMBER})\s*(?:per\s?cent|percent)\b", re.I)
_SCALE = re.compile(rf"(?<![\w.,])({_NUMBER})\s*(million|billion|trillion|mn|bn|tn|m|b)\b(?!\.\d)", re.I)
_SCALE_WORDS = {"million": "mn", "mn": "mn", "m": "mn", "billion": "bn", "bn": "bn", "b": "bn", "trillion": "tn", "tn": "tn"}
_USD = re.compile(rf"(?:\bUS\$|\$|\bUSD)\s?({_NUMBER})(?![\d,])")
_KSHS = re.compile(rf"(?:\bKES|\bKShs?\.?|\bKshs\.?|\bKsh\.?|\bShs?\.?)\s?({_NUMBER})(?![\d,])")
_PERCENT = re.compile(rf"(?<![\w.,])({_NUMBER})\s?%(?!\w)")


def _one_decimal(number: str) -> str:
    """A whole number gets ".0" (5 to 5.0, 980,000 to 980,000.0); a number with decimals is kept as written."""
    return number if "." in number else f"{number}.0"


_MONEY_BEFORE = re.compile(r"(?:US\$|\$|USD|KES|KShs?\.?|Kshs\.?|Ksh\.?|Shs?\.?)\s?$")


def _scale(m) -> str:
    """"1.2 million" to "1.2 mn"; a bare "m" or "b" only after a currency ("$5M"), never "12m users"."""
    word = m.group(2).lower()
    if word in ("m", "b") and not _MONEY_BEFORE.search(m.string[:m.start()]):
        return m.group(0)
    return f"{_one_decimal(m.group(1))} {_SCALE_WORDS[word]}"


def _numbers(text: str) -> str:
    out = _PER_CENT.sub(lambda m: f"{m.group(1)}%", text)
    out = _USD.sub(lambda m: f"USD {_one_decimal(m.group(1))}", out)   # currency first: "Sh40 million" is "Kshs 40.0 million"
    out = _KSHS.sub(lambda m: f"Kshs {_one_decimal(m.group(1))}", out)
    out = _SCALE.sub(_scale, out)
    return _PERCENT.sub(lambda m: f"{_one_decimal(m.group(1))}%", out)


def house_numbers(text: str) -> str:
    """Figures in the team's style: "1.2 million" to "1.2 mn", "$200" to "USD 200.0", "Sh40 billion" to "Kshs 40.0 bn",
    "2%" and "2 per cent" to "2.0%".

    Only a figure tied to a currency, a scale word or a percentage changes, and only by gaining ".0" when it is whole;
    a figure with decimals keeps them (8.75%, Kshs 5.75).  Counts, years and dates are left alone, and so are web
    addresses and the address of a markdown link."""
    if not text:
        return text
    pieces, pos = [], 0
    for m in _PROTECTED.finditer(text):
        pieces.append(_numbers(text[pos:m.start()]))
        pieces.append(m.group(0))
        pos = m.end()
    pieces.append(_numbers(text[pos:]))
    return "".join(pieces)


def house_style(text: str) -> str:
    """Drafted text in the team's style: no dash punctuation (``no_dashes``) and figures as ``house_numbers``."""
    return house_numbers(no_dashes(text))
