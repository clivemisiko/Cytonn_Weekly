"""The drafting-provider contract for the Digital Payments highlights drafter.

A provider does the two LLM-judgment jobs: finding and drafting one company's
highlight (IR site first, then a general search), and drafting the closing
outlook paragraph.  Everything provider-independent - company priority order,
the four-highlight target, shortfall/warning bookkeeping, outlook statistics,
section composition - stays in ``digital_payments.highlights``.

This module also holds the format contract every provider must draft to (word
ranges, opener, NO_STORY) and the small helpers that validate against it, so the
providers cannot drift apart on what a valid highlight looks like.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import date
from typing import Any, Optional, Sequence

from cytonn_weekly.drafting.results import HighlightResult, OutlookResult

BODY_WORDS = (100, 180)
OUTLOOK_WORDS = (20, 50)   # one sentence, as in published #46 and #47
OPENER = "During the week,"

# What counts as a highlight-worthy story, worded once so every provider applies the
# same test (and so falls back from the IR site to the open web in the same cases).
GENUINE_ANNOUNCEMENT = (
    "a product launch, partnership, earnings or business update, research release, "
    "or similar thing the company itself announced"
)
NOT_GENUINE = (
    "analysis, commentary, opinion, investor-advice or market-chatter pieces about "
    "the company or its stock, or are about something else entirely"
)

# How the research team writes: the prompts ask for it, and drafted text is also passed through
# common/plain_style.no_dashes, so a dash the model writes anyway never reaches the analyst (Clive, 16 Dec 2026).
STYLE_RULE = (
    "Style: write as the research team does, in plain, factual sentences. Never use an em dash or an en dash, and "
    "never use a hyphen with spaces around it as punctuation; use a comma, full stop, colon or semicolon instead. "
    "Add no filler or hype words (for example \"pivotal\", \"landscape\", \"game-changer\", \"poised to\", "
    "\"delve\", \"in today's\")."
)

OUTLOOK_SYSTEM = f"""\
You write the closing sentence of the Digital Payments section of a weekly \
investment research report (formal, third person).

Write ONE sentence of {OUTLOOK_WORDS[0]}-{OUTLOOK_WORDS[1]} words that gives the \
average forward P/E of the digital payment stocks tracked, naming the companies \
averaged when they are provided. If the previous week's average is provided, \
say how this week's compares with it (higher, lower or unchanged) and quote that \
figure. Use only the figures given, quoted exactly; add no other figures, \
commentary or outlook. No headings, no links, no formatting marks. {STYLE_RULE}
"""

def outlook_user_message(
    stats: dict[str, Any], highlights: list[dict[str, Any]], *,
    prior_avg_pe: Optional[float] = None, companies: Sequence[str] = (),
) -> str:
    """The outlook prompt body, shared so every provider sees identical inputs."""
    hl = "\n\n".join(f"{h['headline']}\n{h['body']}" for h in highlights) or "(none)"
    stat_lines = "\n".join(f"- {k}: {v}" for k, v in stats.items())
    msg = (
        f"Highlights:\n{hl}\n\nStock table statistics "
        f"(average across companies, week-over-week / year-to-date % price change):\n{stat_lines}"
    )
    if companies:
        msg += f"\n\nCompanies in the average forward P/E: {', '.join(companies)}"
    if prior_avg_pe is not None:
        msg += f"\n\nPrevious week's average forward P/E: {prior_avg_pe}"
    return msg


class DraftingProvider(ABC):
    """Swappable backend for the Weekly Highlights drafter."""

    @abstractmethod
    def find_highlight(
        self,
        company: str,
        ir_domain: str,
        *,
        start: date,
        end: date,
        today: date,
        aliases: Optional[Sequence[str]] = None,
        style_examples: str = "",
    ) -> HighlightResult:
        """Find and draft one highlight for ``company`` from report week start..end.

        Searches the company's IR domain first and falls back to a general
        search only if that yields no usable story; the scope that produced the
        story is recorded in ``search_scope``.  Returns a result with
        ``no_story`` True if neither does.  ``aliases`` (default: just the
        company name) confirm a story is actually about the company.
        """

    @abstractmethod
    def draft_outlook(
        self, table_stats: dict[str, Any], highlights: list[dict[str, Any]], *,
        prior_avg_pe: Optional[float] = None, companies: Sequence[str] = (),
    ) -> OutlookResult:
        """Draft the closing outlook sentence from the table stats (the average forward P/E).

        ``highlights`` are highlight dicts with at least ``headline`` and ``body``.
        ``prior_avg_pe`` is the previous week's average (None when not known) and
        ``companies`` names the companies averaged.  No web search is used and no
        new facts may be introduced.
        """
