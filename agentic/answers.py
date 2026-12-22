from __future__ import annotations

import re

# What a person may say to a question, in their own words. Add a phrase here and every question that asks for that kind of answer takes it.
PHRASES: dict[str, tuple[str, ...]] = {
    "skip": ("skip", "ignore", "leave out", "leave it out", "drop", "remove", "exclude", "not needed", "no need", "forget it", "no", "nope"),
    "add": ("add", "include", "put on the list", "put it on the list", "add it", "keep it", "keep", "yes", "yeah", "ok", "okay", "sure"),
    "absent": ("not in", "not there", "isnt in", "absent", "missing", "not printed", "no rate", "skip", "remove", "leave out", "leave it out"),
    "all": ("none", "none of them", "all", "all of them", "skip all", "none are in", "none are there", "none of these"),
    "same": ("same as", "same fund as", "same as the", "it is", "its", "it s", "that is", "this is", "thats", "is the same as", "matches", "means", "equals"),
}
FILLER = re.compile(r"\b(please|just|the|a|an|for|now|then|kindly)\b")


def plain(text: str) -> str:
    """Lower case, no apostrophes or punctuation, one space between words."""
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9.%$ ]", " ", re.sub(r"['’]", "", str(text).lower()))).strip()


def says(text: str, group: str) -> bool:
    """True when the text holds one of the group's phrases as whole words."""
    t = f" {FILLER.sub('', plain(text))} "
    t = re.sub(r"\s+", " ", t)
    return any(f" {plain(p)} " in t or t.strip() == plain(p) for p in PHRASES[group])


def number(text: str) -> str | None:
    """The first figure in a sentence: 'ndovus rate is 10.47%' gives '10.47'."""
    m = re.search(r"\d+(?:\.\d+)?", str(text))
    return m.group() if m else None


def after_same(text: str) -> str | None:
    """What follows 'same as' (or 'it is', 'that is'): the name of the fund meant, or None when the text has no such lead."""
    t = plain(text)
    for lead in sorted((plain(p) for p in PHRASES["same"]), key=len, reverse=True):
        if t.startswith(lead + " "):
            return t[len(lead):].strip()
    return None
