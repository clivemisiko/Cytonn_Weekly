from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Callable, Optional

from cytonn_weekly.weekly import previous_issue
from cytonn_weekly.weekly.prose import ordinal_word

MAX_BACK = 6          # issues read, at most, to count a streak
SLACK = 0.15          # two totals and a week's figure, each printed to 1 dp, can differ by this much and still agree
_N = r"([\d,]+(?:\s?\.\s?\d+)?)"   # the site's HTML sometimes splits "9.2" into "9 .2"
_COUNTS = {ordinal_word(n): n for n in range(1, 100)}

_TURNOVER = re.compile(rf"equities turnover [a-z ]+? by [\d.]+% to USD {_N} mn", re.I)
_YTD_TURNOVER = re.compile(rf"taking the YTD total turnover to USD {_N} mn", re.I)
_NET = re.compile(rf"with a net (buying|selling) position of USD {_N} mn", re.I)
_COUNT = re.compile(r"net (?:buyers|sellers) for the ([a-z-]+) consecutive week", re.I)
_TURNED = re.compile(r"net (?:buyers|sellers) for the first time in", re.I)
_YTD_NET = re.compile(rf"taking the YTD foreign net (buying|selling) position to USD {_N} mn", re.I)
_PRIOR = re.compile(rf"compared to a net (buying|selling) position of USD {_N} mn recorded in (\d{{4}})", re.I)


@dataclass
class Printed:
    """What one published issue says of its own week's turnover and foreign flows (USD mn, selling negative)."""

    name: str
    friday: date
    turnover: Optional[float] = None
    turnover_ytd: Optional[float] = None
    net: Optional[float] = None
    streak: Optional[int] = None        # weeks in the same direction, when the issue says
    net_flow_ytd: Optional[float] = None
    prior_year: Optional[float] = None


def _number(text: str) -> float:
    return float(re.sub(r"[\s,]", "", text))


def _signed(m: Optional[re.Match]) -> Optional[float]:
    return None if m is None else _number(m.group(2)) * (1 if m.group(1).lower() == "buying" else -1)


def read_issue(issue: Optional[previous_issue.Issue], friday: date) -> Optional[Printed]:
    """The issue's weekly turnover paragraph, or None when the issue is not the one of the week ending ``friday``."""
    section = issue.section("equities") if issue is not None else None
    if section is None or issue.published is None or not friday <= issue.published < friday + timedelta(days=7):
        return None
    text = " ".join(previous_issue.html_paragraphs(section.get("body") or ""))
    start = re.search(r"During the week, equities turnover", text, re.I)   # a Monthly prints the month's figures first
    if start is None:
        return None
    text = text[start.start():start.start() + 1200]
    out = Printed(f"Cytonn Weekly published on {issue.published.isoformat()} ({issue.url})", friday)
    if m := _TURNOVER.search(text):
        out.turnover = _number(m.group(1))
    if m := _YTD_TURNOVER.search(text):
        out.turnover_ytd = _number(m.group(1))
    out.net, out.net_flow_ytd = _signed(_NET.search(text)), _signed(_YTD_NET.search(text))
    prior = _PRIOR.search(text)
    if prior and int(prior.group(3)) == friday.year - 1:
        out.prior_year = _signed(prior)
    if _TURNED.search(text):
        out.streak = 1
    elif m := _COUNT.search(text):
        out.streak = _COUNTS.get(m.group(1).lower())
    return out


class PastIssues:
    """The issues before this week's, newest first, each read once and only when asked for."""

    def __init__(self, previous_friday: date, newest: Optional[previous_issue.Issue],
                 fetch: Callable[[date], Optional[previous_issue.Issue]]):
        self.friday, self.fetch = previous_friday, fetch
        self.read: list[Optional[Printed]] = [read_issue(newest, previous_friday)]

    def at(self, back: int) -> Optional[Printed]:
        """The issue ``back`` weeks before last week's (0 is last week's); None when it, or one after it, is missing."""
        while len(self.read) <= back and self.read[-1] is not None:
            friday = self.friday - timedelta(days=7 * len(self.read))
            # published over the weekend after its Friday, so the newest issue up to the following Thursday is that week's
            self.read.append(read_issue(self.fetch(friday + timedelta(days=6)), friday))
        return self.read[back] if back < len(self.read) else None

    def total_before(self, total: str, week: str) -> tuple[list[tuple[float, str]], str]:
        """([(figure, where printed)] that add up to the running total at last week's close, a note on how it was settled).

        Last week's printed total is used when it equals the one before plus last week's figure.  When it does not, the
        one before plus last week's figure is used and the note says so.  Empty when no issue gives it."""
        last, before = self.at(0), self.at(1)
        if last is None or getattr(last, total) is None:
            return [], ""
        printed = getattr(last, total)
        if before is None or before.friday.year != last.friday.year or getattr(before, total) is None or getattr(last, week) is None:
            return [(printed, last.name)], ""
        worked = getattr(before, total) + getattr(last, week)
        if abs(worked - printed) <= SLACK:
            return [(printed, last.name)], ""
        return ([(getattr(before, total), before.name), (getattr(last, week), last.name)],
                f"Last week's issue prints a running total of {printed:,.1f}, but the issue before it plus last week's figure gives "
                f"{worked:,.1f}, so the second is used: check which is right")

    def streak(self) -> Optional[int]:
        """How many weeks, up to last week, the net position has kept last week's direction; None when it cannot be told."""
        last = self.at(0)
        if last is None or last.net is None:
            return None
        for back in range(MAX_BACK):
            issue = self.at(back)
            if issue is None or issue.net is None:
                return None
            if (issue.net > 0) != (last.net > 0):
                return back
            if issue.streak is not None:
                return back + issue.streak
        return None

    def prior_year(self) -> tuple[Optional[float], str, str]:
        """(last year's net position, where printed, a note): the figure two issues agree on, newest first."""
        seen: list[tuple[float, str]] = []
        for back in range(4):
            issue = self.at(back)
            if issue is None or issue.friday.year != self.friday.year:
                break
            if issue.prior_year is None:
                continue
            if any(v == issue.prior_year for v, _ in seen):
                odd = [f"{v:,.1f}" for v, _ in seen if v != issue.prior_year]
                return issue.prior_year, issue.name, (f"A recent issue prints last year's position as {', '.join(odd)}; the figure "
                                                      "two issues agree on is used" if odd else "")
            seen.append((issue.prior_year, issue.name))
        return None, "", ""
