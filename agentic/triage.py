from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any

from cytonn_weekly.common.computed import CARRIED_FORWARD
from cytonn_weekly.review.blocks import UNAVAILABLE_PART
from cytonn_weekly.review.figures import MISMATCH, MISSING, NOT_IMPLEMENTED, SOURCES_DISAGREE
from cytonn_weekly.review.model import ACCEPT, FIX_NEEDED, FLAGGED

from wording import flag_text, plain, without_command

# How soon a message needs the analyst, most urgent first.  Nothing is dropped: every message is in one of the three.
FIX, LOOK, INFO = LEVELS = ("fix", "look", "info")

_FIX_KINDS = {MISMATCH, MISSING, CARRIED_FORWARD, NOT_IMPLEMENTED}
# Two readings of one figure this close are its rounding (31,874.15 against the 31,874.00 CBK announced), not a disagreement.
_ROUNDING = Decimal("0.0001")
# Notes about something the draft did not need, or did as the team asks.  A note that matches none of these is worth a look.
_ROUTINE = re.compile("|".join((
    r"not searched \(", r"nothing qualifying found", r"no story found for the week", r"not a genuine announcement",
    r"reports the same event as", r"^No Treasury bond auction ", r"the fixed income team's rule", r"accepted amount is the sum of its three tenors",
    r"was left out because its value date", r"which this part does not cover", r"located by the workbook's own formulas",
    r"\(not in the report table\) left empty")))
_TWO_VALUES = re.compile(r"typed as (-?[\d.,]*\d)%?, but the uploaded .+? has (-?[\d.,]*\d)")


def _close(values: list[Any]) -> bool:
    try:
        found = [Decimal(str(v).replace(",", "")) for v in values]
    except InvalidOperation:
        return False
    return len(found) > 1 and max(found) - min(found) <= _ROUNDING * max(abs(v) for v in found)


def _flag_level(ref: str, flag: Any) -> str:
    if flag.kind in _FIX_KINDS or ref.endswith(": not drawn"):
        return FIX
    if flag.kind == SOURCES_DISAGREE and _close([s.get("normalized") for s in flag.sources]):
        return INFO
    if ref.endswith((": points of the series", ": rows of the series")):   # the chart is drawn; a gap or a skipped row is only listed
        return INFO
    return LOOK


def level(item: Any) -> str:
    """A flagged item is as urgent as its most urgent flag, until the analyst has answered it."""
    if item.resolution == FIX_NEEDED:
        return FIX
    if item.status != FLAGGED or item.resolution == ACCEPT:
        return INFO
    flags = item.detail if isinstance(item.detail, list) else []
    return min((_flag_level(item.ref, f) for f in flags), key=LEVELS.index, default=LOOK)


def _note_level(text: str, said: str) -> str:
    if _ROUTINE.search(text):
        return INFO
    pair = _TWO_VALUES.search(text)
    # the two figures are only its rounding apart, or a flag already asks about them
    return INFO if pair and (_close(list(pair.groups())) or all(v in said for v in pair.groups())) else LOOK


def groups(review: Any) -> dict[str, list[dict[str, str]]]:
    """Every flag, missing part and note of a draft, plus the pieces the model wrote, by how soon it needs the analyst."""
    out: dict[str, list[dict[str, str]]] = {name: [] for name in LEVELS}
    for item in review.review_items:
        if item.status == FLAGGED and item.kind != UNAVAILABLE_PART:
            why = [flag_text(f) for f in item.detail] if isinstance(item.detail, list) else [plain(item.detail or "")]
            out[level(item)].append({"ref": item.ref, "why": why[0] if why else ""})
    said = " ".join(row["why"] for rows in out.values() for row in rows)
    section = review.section
    out[FIX] += [{"ref": f"{b.get('title', '')}: not written", "why": plain(b.get("reason", ""))}
                 for b in section.get("blocks", []) if b.get("kind") == "unavailable"]
    out[FIX] += [{"ref": b.get("title", ""), "why": f"it ends with “{word}”, which reads as an instruction to me and would be printed. Send the text again without it"}
                 for b in section.get("blocks", []) if b.get("kind") == "supplied" and (word := without_command(b.get("body_md") or "")[1])]
    pieces = [b for b in section.get("blocks", []) if b.get("kind") == "narrative"] + [i for i in section.get("items", []) if i.get("kind") == "highlight"]
    if pieces:
        names = "; ".join(f"“{str(p.get('headline') or p.get('title') or 'untitled').rstrip('.')}”" for p in pieces)
        out[LOOK].append({"ref": f"Pieces the model wrote ({len(pieces)})",
                          "why": f"{names}. Check that each happened this week and says what its source says"})
    for note in section.get("warnings") or []:
        if isinstance(note, str):
            out[_note_level(note, said)].append({"ref": "", "why": plain(note)})
    return out
