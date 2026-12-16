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


def report_text(text: str) -> str:
    """Text ready to print in the report: links reduced to their phrase, "[n]" markers and web addresses removed,
    dash punctuation replaced (see ``no_dashes``)."""
    if not text:
        return text or ""
    out = _MD_LINK.sub(r"\1", text)
    out = _MARKER.sub("", out)
    out = _BARE_URL.sub("", out)
    out = re.sub(r"[ \t]+([.,;:])", r"\1", out)
    return no_dashes(out)
