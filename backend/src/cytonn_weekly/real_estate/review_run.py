"""Runs the weekly Real Estate pipeline up to the analyst's review.

    confirmed snips -> draft each sector from its own snips -> fetch REIT prices -> compose -> check -> review

The weekly section is written only from the images the analyst uploaded and confirmed (real_estate/snips.py), one
sector at a time; nothing is searched for it.  A sector with no confirmed snip is left out and says so.  The REITs
sector is the Ibuka table, the standing text carried from the newest saved review, and a closing outlook.  ``BRIEFS``
and ``GROUPS`` are the web-search themes the Markets Reviews' Real Estate still uses (periodic/real_estate.py).
"""

from __future__ import annotations

import logging
import os
import re
from dataclasses import replace
from datetime import date, datetime
from typing import Any, Callable, Optional

from cytonn_weekly.charts import reit_chart
from cytonn_weekly.charts.reit_chart import reit_chart_block
from cytonn_weekly.charts.store import attach as attach_chart_files
from cytonn_weekly.common import sources as source_store
from cytonn_weekly.common.computed import PLAIN, PLAIN_PCT, carried_block, computed_block, pct_change
from cytonn_weekly.common.formatting import PRICE, round_half_up
from cytonn_weekly.review.blocks import (
    build_review,
    check_section,
    grouped,
    narrative_block,
    numbered,
    table_block,
    unavailable_block,
)
from cytonn_weekly.common.run_events import Observer, fetch_source, report_blocks
from cytonn_weekly.review import store as review_store
from cytonn_weekly.review.model import CoordinatorReview
from cytonn_weekly.drafting.base import NarrativeBrief, NarrativeProvider
from cytonn_weekly.drafting.drafter import draft_pieces
from cytonn_weekly.drafting.factory import get_narrative_provider
from cytonn_weekly.real_estate import fetcher, snips
from cytonn_weekly.weekly import previous_issue as issues
from cytonn_weekly.weekly.prose import Figures, direction, join_names, published, try_fetch
from cytonn_weekly.weekly.week import latest_friday, ordinal

log = logging.getLogger(__name__)
SECTION = "real_estate"
TITLE = "Real Estate"
N_SUBSECTIONS = 4

# The team's preferred sites (supplied by the owner, 2026-10-29), searched first by every brief after its own. Nation, Business
# Daily and Bloomberg are never read by the tool (equities/source_policy.json): the analysts send snips of them.
_PREFERRED_SITES_TEXT = """
standardmedia.co.ke
"""
_HOST = re.compile(r"[a-z0-9-]+(\.[a-z0-9-]+)+")
# Social media is never a cited source: left out of the open-web pass.
SOCIAL_DOMAINS = ("x.com", "twitter.com", "facebook.com", "instagram.com", "tiktok.com")


def preferred_sites(text: str) -> tuple[str, ...]:
    """One lowercase hostname a line (no scheme, path or space, at least one dot), duplicates dropped.

    ValueError naming every refused line."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    bad = [line for line in lines if not _HOST.fullmatch(line)]
    if bad:
        raise ValueError("not a lowercase hostname: " + ", ".join(repr(b) for b in bad))
    return tuple(dict.fromkeys(lines))


PREFERRED_SITES = preferred_sites(_PREFERRED_SITES_TEXT)

# The sources the investments team named on 2026-10-30.
_KNIGHT_FRANK = ("knightfrank.com", "content.knightfrank.com")
_HASS_CONSULT = "hassconsult.co.ke"   # to be confirmed by Clive
_KENYA = "in Kenya, published during the report week"
_BRIEFS: list[NarrativeBrief] = [
    NarrativeBrief(
        id="residential", section=TITLE, label="Residential and mortgage lending",
        focus=f"mortgage lending statistics, mortgage products or residential property market data {_KENYA}",
        preferred_domains=("centralbank.go.ke", "kba.co.ke", "kmrc.co.ke", "knbs.or.ke", *_KNIGHT_FRANK, _HASS_CONSULT),
    ),
    NarrativeBrief(
        id="affordable_housing", section=TITLE, label="Affordable housing",
        focus=f"affordable housing programme funding, delivery, policy or levy developments {_KENYA}",
        preferred_domains=("housing.go.ke", "bomayangu.go.ke"),
    ),
    NarrativeBrief(
        id="hospitality", section=TITLE, label="Hospitality and tourism",
        focus=f"hotel, tourism arrivals, tourism earnings or hospitality investment developments {_KENYA}",
        preferred_domains=("tourism.go.ke", "ktb.go.ke"),
    ),
    NarrativeBrief(
        id="infrastructure", section=TITLE, label="Infrastructure",
        focus=f"road, rail, port, energy or urban infrastructure project financing or delivery {_KENYA}",
    ),
    NarrativeBrief(
        id="commercial", section=TITLE, label="Commercial office, retail and industrial",
        focus=f"office, retail mall, warehouse or industrial property market data or major transactions {_KENYA}",
        preferred_domains=_KNIGHT_FRANK,
    ),
    NarrativeBrief(
        id="land", section=TITLE, label="Land",
        focus=f"land prices, land policy or land-registration developments {_KENYA}",
        preferred_domains=(_HASS_CONSULT,),
    ),
]
BRIEFS: list[NarrativeBrief] = [
    replace(b, preferred_domains=tuple(dict.fromkeys(b.preferred_domains + PREFERRED_SITES)), blocked_domains=SOCIAL_DOMAINS)
    for b in _BRIEFS
]


# The issue's group headings (issues 891, 893, 894, 895).  "Commercial Sector" has not been seen in an issue yet.
GROUPS = {"residential": "Residential Sector", "affordable_housing": "Residential Sector",
          "hospitality": "Hospitality Sector", "infrastructure": "Infrastructure Sector",
          "land": "Land Sector", "commercial": "Commercial Sector"}
REITS_GROUP = "Real Estate Investment Trusts (REITs)"


def group_of(block: dict[str, Any]) -> Optional[str]:
    if block.get("sector") in snips.LABELS:
        return snips.LABELS[block["sector"]]
    if block.get("id") == "reits":
        return REITS_GROUP
    return GROUPS.get(block.get("brief_id")) if block.get("kind") == "narrative" else None


def layout(section: dict[str, Any], report_type: str) -> list[dict[str, Any]]:
    """The section's blocks as the weekly prints them: numbered groups, lettered stories, REITs last.

    Worked out when shown, never stored, so a review saved before groups existed shows them too.  Every
    other section, and the Markets Reviews' Real Estate, get their blocks back unchanged.
    """
    blocks = section.get("blocks", [])
    if report_type != "weekly" or section.get("section") != SECTION:
        return blocks
    sectored = any(b.get("sector") for b in blocks)
    return grouped(blocks, group_of, snips.LABELS["reits"] if sectored else REITS_GROUP)


FACTS_ONLY = ("Write only from facts that appear in the supplied sources: a figure, a named proposal or a named event. Every "
              "sentence must rest on one of them and be quoted. Leave out any sentence you cannot support, and make no "
              "general statement, forecast or advice that the sources do not state.")
SNIP_FOCUS = "the figures, named proposals and named events in the analyst's snips and article links for this sector"
# Every snip sector is drafted. The Markets Review link paragraph, the hospitality outlook and the REITs outlook are the
# analyst's own text (analyst_block), and the REITs prices are worked out from the Ibuka rows, so REITs has no snips or brief.
SECTOR_BRIEFS: list[NarrativeBrief] = [
    NarrativeBrief(id=sid, section=TITLE, label=label, focus=SNIP_FOCUS, opener=None, context=FACTS_ONLY,
                   **({"takeouts": True, "words": (110, 420)} if sid == "industry" else {}),
                   **({"words": (120, 320)} if sid == "hospitality" else {}))
    for sid, label in snips.SECTORS
]

NEEDS_BEDROCK = ("The weekly Real Estate section is written from the snips you upload, and reading and drafting them needs "
                 "the production model on Amazon Bedrock (CYTONN_LLM_PROVIDER=bedrock). This server is not using it, so nothing was drafted.")
REITS_UNBLOCK = "Add the REIT prices by hand from the NSE Ibuka weekly summary when it is out, then draft again."
UNBLOCK = "Upload a snip for this sector, read and confirm it, or give me an article link for it, then draft again."
PLACEHOLDER = "Analyst to add the standing text"
INDUSTRY_CLOSING = "Industry reports: link to the Markets Review"
HOSPITALITY_OUTLOOK = "Hospitality: going forward"
REITS_OUTLOOK = "Real Estate sector outlook"
OUTLOOK_OPENING = "We expect Kenya's Real Estate sector to remain resilient, supported by: "
BENEFITS_START = "REITs offer various benefits"   # how the standing text opens in the published issues
CHALLENGES_LEAD = re.compile(r"challenges\b[^.]*:\s*$")
CHALLENGES_END = "Together,"
OUTLOOK_STARTS = ("We expect", "Going forward")
LOWER_ROMAN = ("i", "ii", "iii", "iv", "v", "vi", "vii", "viii", "ix", "x")


def analyst_block(block_id: str, title: str, sector: str, **extra: Any) -> dict[str, Any]:
    """A part only the analyst can write: a carried block with no text, flagged until they write it by editing the paragraph."""
    return {**carried_block(block_id, title, f"Analyst to write: {title}", {"note": "the tool writes no text here"}),
            "sector": sector, "role": "analyst", "placeholder": True, **extra}


def outlook_block(headlines: list[str], reits: dict[str, Any]) -> dict[str, Any]:
    """The section's closing outlook as the issues word it: the usual opening, then the week's story headlines and the REITs
    that are up since the year end. No model writes it, so nothing is added to what the draft already says. It is a
    suggestion the analyst edits (the reasons against are theirs); with nothing to list, it is left for them to write."""
    reasons = [h.strip().rstrip(".") for h in headlines if h.strip()]
    up = [(r["name"], round_half_up((r["price"] / r["ytd_base_price"] - 1) * 100, 1))
          for r in reits["rows"] if r.get("price") and r.get("ytd_base_price")]
    up = [(name, gain) for name, gain in up if gain > 0]
    if up:
        reasons.append(f"the improved YTD performance of {join_names([n for n, _ in up])}, whose unit prices increased by "
                       f"{join_names([f'{g}%' for _, g in up])}{', respectively' if len(up) > 1 else ''}")
    if not reasons:
        return analyst_block("outlook_reits", REITS_OUTLOOK, "reits", outlook=True)
    listed = [f"{LOWER_ROMAN[n]}) {reason}" for n, reason in enumerate(reasons[:len(LOWER_ROMAN)])]
    text = OUTLOOK_OPENING + (", ".join(listed[:-1]) + ", and " if len(listed) > 1 else "") + listed[-1] + "."
    return {**carried_block("outlook_reits", REITS_OUTLOOK, text, {"note": "put together from this week's draft"}),
            "sector": "reits", "role": "suggested", "outlook": True}


_TOTALS = re.compile(r"In terms of cumulative trading activity, (.{10,120}?) have recorded total traded volumes of (.{5,60}?) units", re.I)
_AS_AT = re.compile(r"traded at Kshs .{0,80}?as at (\d{1,2})[a-z ]*([A-Z][a-z]+ \d{4})")


def printed_totals(issue: Optional[Any]) -> Optional[dict[str, Any]]:
    """The units each REIT has traded to date (mn) as a published issue prints them, with the date its prices are as at.
    None when the issue does not print them: NSE's summary gives the week's volume only, so no total is ever guessed."""
    section = issue.section("real-estate") if issue is not None else None
    if section is None:
        return None
    text = " ".join(" ".join(issues.html_paragraphs(section.get("body") or "")).split())
    found, day = _TOTALS.search(text), _AS_AT.search(text)
    if found is None or day is None:
        return None
    names = re.split(r", | and ", found.group(1))
    amounts = re.findall(r"([\d,]+(?:\.\d+)?) mn", found.group(2))
    keys = {name.upper(): key for key, name, _ in fetcher.REITS}
    if len(names) != len(amounts) or any(n.strip().upper() not in keys for n in names):
        return None
    try:
        as_of = datetime.strptime(f"{day.group(1)} {day.group(2)}", "%d %B %Y").date()
    except ValueError:
        return None
    return {"as_of": as_of, "source": f"Cytonn Weekly published on {issue.published} ({issue.url})",
            "mn": {keys[n.strip().upper()]: float(a.replace(",", "")) for n, a in zip(names, amounts)}}


def _base_decimals(price: float) -> int:
    """A starting price prints as NSE gives it, 27.36, and 11.0 for a whole one, as #47 to #49.2026 do."""
    return 1 if round_half_up(price, 1) == round_half_up(price, 2) else 2


def reits_prices_block(reits: dict[str, Any], week_ending: Optional[date] = None,
                       totals: Optional[dict[str, Any]] = None) -> Optional[dict[str, Any]]:
    """The REIT paragraphs in the order and wording of #49.2026, worked out from Ibuka's unrounded prices; the checker works
    every figure out again. A change whose earlier summary was not found is left out. ``totals`` is ``printed_totals`` of
    the previous issue: the units traded to date go on from it."""
    rows = [r for r in reits["rows"] if r.get("price") is not None]
    if not rows:
        return None
    src = f"{fetcher.SOURCE_NAME} as at {reits['as_of']}"
    inception = float(fetcher.INCEPTION_PRICE)
    as_of = date.fromisoformat(reits["as_of"])
    as_at = ordinal(as_of)
    figs = Figures()
    notes: list[str] = []

    def move(r: dict[str, Any], kind: str, what: str) -> Optional[tuple[str, str, str, float]]:
        """(change, starting price, its date, the change's value) since the year end or a year ago."""
        base, day = r.get(f"{kind}_price"), reits.get(f"{kind}_as_of")
        if base is None or not day:
            return None
        key = f"{r['reit'].lower()}_{kind}"
        pair = {"price": published(r["price"], src), "base": published(base, f"{fetcher.SOURCE_NAME} as at {day}")}
        change = figs.add(f"{key}_change", f"{r['name']} {what}", PLAIN_PCT, 1, pair, pct_change("price", "base"))
        was = figs.add(key, f"{r['name']} unit price on {day}", PRICE, _base_decimals(base), {"base": pair["base"]})
        if kind == "ytd_base":
            rounded = round_half_up((r["price"] / float(round_half_up(base, 1)) - 1) * 100, 1)
            if rounded != round_half_up(figs.value(f"{key}_change"), 1):
                notes.append(f"Rounding: {r['name']}'s YTD change is worked from NSE's unrounded {base}. From that price rounded to 1 decimal, "
                             f"as the published issues do, it would print {abs(rounded)}% instead of {change}.")
        return change, was, ordinal(date.fromisoformat(day)), figs.value(f"{key}_change")

    prices, changes = {}, {}
    for r in rows:
        key = r["reit"].lower()
        prices[r["reit"]] = figs.add(f"{key}_price", f"{r['name']} unit price", PRICE, fetcher.PRICE_DECIMALS, {"price": published(r["price"], src)})
        changes[r["reit"]] = figs.add(f"{key}_change", f"{r['name']} change from the inception price", PLAIN_PCT, 1,
                                      {"price": published(r["price"], src)},
                                      ["mul", ["div", ["sub", "price", inception], inception], 100])

    def since(r: dict[str, Any], up: str, down: str) -> str:
        return up if figs.value(f"{r['reit'].lower()}_change") >= 0 else down

    acorn = [r for r in rows if r["reit"].startswith("ACORN")]
    others = [r for r in rows if not r["reit"].startswith("ACORN")]
    text: list[str] = []    # one paragraph each, as the issue prints them
    short: list[str] = []   # the section summary's REIT item, as #48 and #49.2026 word it: no volumes, no Acorn gains
    first = None
    for n, r in enumerate(acorn):
        said = []
        if n == 0:
            short.append(f"On the Nairobi Securities Exchange (NSE) Unquoted Securities Platform (USP), {join_names([x['name'] for x in acorn])} "
                         f"traded at {join_names(['Kshs ' + prices[x['reit']] for x in acorn])} "
                         f"per unit{', respectively,' if len(acorn) > 1 else ''} as at {as_at}.")
            said.append(short[0])
        ytd, yoy = move(r, "ytd_base", "year-to-date change"), move(r, "year_ago", "change on a year ago")
        if ytd:
            change, was, day, value = ytd
            first = value if n == 0 else first
            lead = "On a Year-to-Date (YTD) basis, " if n == 0 else "Similarly, " if first is not None and first * value > 0 else ""
            said.append(f"{lead}{r['name']}'s unit price " + (f"was unchanged{' YTD' if n else ''} from" if value == 0 else
                        f"{direction(value, 'increased', 'decreased')} by {change}" + (f" YTD to Kshs {prices[r['reit']]} as at {as_at} from" if n else " from"))
                        + f" Kshs {was} as at {day}.")
        if yoy:
            change, was, day, value = yoy
            whose = "the unit price" if ytd else f"{r['name']}'s unit price"
            said.append(f"On a {'year-on-year (y/y)' if n == 0 else 'y/y'} basis, {whose} "
                        + ("was unchanged" if value == 0 else f"{direction(value, 'gained', 'lost')} {change}") + f" from Kshs {was} recorded on {day}.")
        said.append(f"Since its inception, {'the ' + r['name'].removeprefix('Acorn ') if ytd or yoy else r['name']} has recorded a "
                    f"{changes[r['reit']]} {since(r, 'gain', 'loss')} from its initial price of Kshs {inception:.1f} per unit.")
        text.append(" ".join(said))
    for r in others:
        price, change = prices[r["reit"]], changes[r["reit"]]
        short.append(f"{'Additionally, ' if acorn else ''}{r['name']} traded at Kshs {price} per unit{'' if acorn else f' as at {as_at}'}, "
                     f"a {change} {since(r, 'gain', 'loss')} from its Kshs {inception:.1f} inception price.")
        said = [f"{'Meanwhile, ' if acorn else ''}{r['name']} closed at Kshs {price} per unit as at {as_at}, representing a {change} "
                f"{since(r, 'gain', 'decline')} from its inception price of Kshs {inception:.1f}."]
        for found, basis, verbs in ((move(r, "ytd_base", "year-to-date change"), "YTD", ("increased by", "decreased by")),
                                    (move(r, "year_ago", "change on a year ago"), "y/y", ("gained", "lost"))):
            if found:
                moved, was, day, value = found
                said.append(f"On a {basis} basis, its unit price " + ("was unchanged" if value == 0 else f"{direction(value, *verbs)} {moved}")
                            + f" from Kshs {was} {'as at' if basis == 'YTD' else 'recorded on'} {day}.")
        text.append(" ".join(said))
    if volumes := _volumes_text(reits, rows, figs, notes, as_of, week_ending, totals):
        text.append(volumes)
    sources = [{"name": fetcher.SOURCE_NAME, "url": reits["source_url"]}]
    return {**computed_block("reits_prices", "REITs weekly performance", "\n\n".join(text), figs.items, sources=sources, notes=notes),
            "sector": "reits", "summary": " ".join(short)}


def _volumes_text(reits: dict[str, Any], rows: list[dict[str, Any]], figs: Figures, notes: list[str], as_of: date,
                  week_ending: Optional[date], totals: Optional[dict[str, Any]]) -> str:
    """The units traded to date, going on from the last issue's printed totals, and the week's from NSE's summary."""
    said = []
    src = f"{fetcher.SOURCE_NAME} as at {reits['as_of']}"
    known = all(r.get("volume") is not None for r in rows)
    prior = date.fromisoformat(reits["prior_as_of"]) if reits.get("prior_as_of") else None
    why = ""
    if totals is None or any(r["reit"] not in totals["mn"] for r in rows):
        why = "the previous issue does not print them"
    elif totals["as_of"] == as_of:
        add = False
    elif known and prior is not None and prior <= totals["as_of"] < as_of:
        add = True
    else:
        why = f"the previous issue's are as at {totals['as_of'].isoformat()}, and NSE's volumes since then are not all known"
    if why:
        notes.append(f"The units traded to date are left out: {why}. NSE's summary gives the week's volume only.")
    else:
        order = sorted(rows, key=lambda r: -totals["mn"][r["reit"]])   # the largest first, as the issues print them
        amounts = []
        for r in order:
            given = {"printed": published(totals["mn"][r["reit"]], totals["source"])}
            if add:
                given["week"] = published(r["volume"], src)
            amounts.append(figs.add(f"{r['reit'].lower()}_units_to_date", f"{r['name']} units traded to date (mn)", PLAIN, 1, given,
                                    ["add", "printed", ["div", "week", 1_000_000]] if add else None,
                                    flag="worked out from the total the previous issue prints to 1 dp plus the week's units, so it can be 0.1 away "
                                         "from the team's running total: check it against theirs" if add and r["volume"] else "") + " mn")
        said.append(f"In terms of cumulative trading activity, {join_names([r['name'] for r in order])} "
                    f"{'have' if len(order) > 1 else 'has'} recorded total traded volumes of {join_names(amounts)} units"
                    f"{', respectively' if len(order) > 1 else ''}.")
    if known:
        when = "during the week" if week_ending is None or (week_ending - as_of).days < 7 else f"in the week to {ordinal(as_of)}"
        traded, idle = [r for r in rows if r["volume"]], [r for r in rows if not r["volume"]]
        units = [figs.add(f"{r['reit'].lower()}_units", f"{r['name']} units traded in the week", PLAIN, 0, {"volume": published(r["volume"], src)},
                          in_text=bool(r["volume"])) for r in rows]
        if not traded:
            said.append(f"Notably, there were no units of {join_names([r['name'] for r in rows])} traded on the Unquoted Securities Platform (USP) {when}.")
        else:
            got = [u for r, u in zip(rows, units) if r["volume"]]
            said.append(f"The volume{'s' if len(got) > 1 else ''} traded {when} for {join_names([r['name'] for r in traded])} came in at "
                        f"{join_names(got)} units{', respectively' if len(got) > 1 else ''}"
                        + (f", with no trades recorded for {join_names([r['name'] for r in idle])}" if idle else "") + ".")
    else:
        notes.append("The week's volumes are left out: NSE's summary does not give one for every REIT.")
    return " ".join(said)


def standing_text(paragraphs: list[str]) -> Optional[str]:
    """The REITs standing text from a published issue's Real Estate section: the sentence that leads into the challenges (from
    the benefits sentence when there is one) and the list, numbered i., ii., iii. as printed; None when there is no list.

    The lead-in is reworded from week to week, so it is found by the colon it ends on, not by how it opens."""
    lead = next((i for i, p in enumerate(paragraphs) if CHALLENGES_LEAD.search(p)), None)
    if lead is None:
        return None
    first = paragraphs[lead]
    start = next((i for i in range(lead, -1, -1) if paragraphs[i].startswith(BENEFITS_START)), None)
    if start is None and BENEFITS_START in first:   # the benefits sentence ends the week's prices paragraph
        first = first[first.index(BENEFITS_START):]
    lines = [*paragraphs[start:lead], first] if start is not None else [first]
    n: Optional[int] = 0
    for p in paragraphs[lead + 1:]:
        if p.startswith(OUTLOOK_STARTS):
            break
        if p.startswith(CHALLENGES_END):
            n = None
        if n is not None and n < len(LOWER_ROMAN):
            lines.append(f"{LOWER_ROMAN[n]}. {p}")
            n += 1
        else:
            lines.append(p)
    return "\n".join(lines)


def standing_block(approved: Optional[CoordinatorReview], issue: Optional[Any] = None) -> dict[str, Any]:
    """The REITs standing text, never written by the model. In order: the newest APPROVED Real Estate review's copy, else the
    previous published issue's text (cytonnreport.com), else a placeholder the analyst fills in by editing the paragraph."""
    from cytonn_weekly.fixed_income.weekly import _carried

    old = next((b for b in (approved.section.get("blocks", []) if approved else [])
                if b.get("id") == "standing" and b.get("kind") == "carried" and not b.get("placeholder")), None)
    extra = {"sector": "reits", "role": "standing"}
    title = "Standing text: the benefits of REITs and their challenges"
    if old is not None:
        week = approved.section.get("week_end")
        return {**carried_block("standing", old["title"], old["body_md"],
                                {"published": week, "note": f"taken from this tool's approved Real Estate review (run {approved.run_id}, "
                                                            f"week ending {week}); the text does not change from week to week"}), **extra}
    if issue is not None:
        found = _carried(issue, "standing", title, standing_text, slugs=("real-estate",))
        if found["kind"] == "carried":
            return {**found, **extra}
    return {**carried_block("standing", title, PLACEHOLDER,
                            {"note": "no approved Real Estate review and no previous issue holds this text; type it by editing this paragraph"}),
            **extra, "placeholder": True}


def industry_briefs(friday: date) -> list[NarrativeBrief]:
    """One brief for each report the analyst confirmed or linked: a PDF's pages are one report, every image and link its own."""
    base = next(b for b in SECTOR_BRIEFS if b.id == "industry")
    reports: dict[str, list[str]] = {}
    for s in source_store.list_for(base.label, friday):
        reports.setdefault(s.url.split("#")[0], []).append(s.id)
    return [replace(base, id=base.id if n == 0 else f"{base.id}_{n + 1}", source_ids=tuple(ids))
            for n, ids in enumerate(reports.values())]


def compose(draft: dict[str, Any], reits: dict[str, Any], standing: dict[str, Any], have: Optional[set[str]] = None,
            week_ending: Optional[date] = None, files: Optional[dict[str, dict[str, bytes]]] = None,
            totals: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """Sector by sector in the issue's order: a sector with a drafted piece, else, when it had snips, a part saying why nothing
    was drafted. A sector with no snip is left out without a word: the analyst chose not to cover it (Clive, 2026-12-15).

    With ``week_ending`` the REITs bar chart is drawn after the REITs paragraph, and the files of a drawn chart are added to ``files``."""
    pieces = {p["brief_id"]: p for p in draft["pieces"]}
    skipped = draft.get("skipped", {})
    blocks: list[dict[str, Any]] = []

    def missing(brief: NarrativeBrief, block_id: str, title: str) -> dict[str, Any]:
        reason = skipped.get(brief.id) or "The snips gave no claim that held up against their text, so nothing was drafted."
        return {**unavailable_block(block_id, title, reason, UNBLOCK), "sector": brief.id}

    closing = {"industry": analyst_block("industry_closing", INDUSTRY_CLOSING, "industry"),
               "hospitality": analyst_block("hospitality_going_forward", HOSPITALITY_OUTLOOK, "hospitality")}
    for b in SECTOR_BRIEFS:
        found = [p for pid, p in pieces.items() if pid == b.id or (b.id == "industry" and pid.startswith("industry_"))]
        for p in found:
            blocks.append({**narrative_block(f"sector_{p['brief_id']}", p), "sector": b.id})
        if found and b.id in closing:
            blocks.append(closing[b.id])
        elif not found and b.id in (have or set()):
            blocks.append(missing(b, f"sector_{b.id}", b.label))
    if (prices := reits_prices_block(reits, week_ending, totals)) is not None:
        blocks.append(prices)
    elif reits.get("missing"):   # no Ibuka summary this week: say so where the paragraph would be, and carry on
        blocks.append({**unavailable_block("reits_prices", "REITs", reits["warnings"][0], REITS_UNBLOCK), "sector": "reits"})
    chart = None
    if prices is not None and week_ending is not None:   # the REITs bar chart, worked out from the same Ibuka rows
        chart, drawn_files = reit_chart_block(reits, week_ending)
        blocks.append(chart)
        if files is not None:
            files.update(drawn_files)
    if not reits.get("missing"):   # an all-empty table would flag each REIT for the one missing summary, and take the REITs heading with it
        blocks.append({**table_block("reits", "REITs weekly performance", fetcher.COLUMNS, reits["rows"], "reit", "name",
                                     {"name": fetcher.SOURCE_NAME, "url": reits["source_url"], "as_of": reits["as_of"]}),
                       "sector": "reits", "export": False})   # the review screen's table; the Word file prints the paragraph
    blocks.append(standing)
    blocks.append(outlook_block([b.get("headline", "") for b in blocks if b["kind"] == "narrative"], reits))
    sectors = {b["sector"] for b in blocks if b["kind"] == "narrative"}
    content = {
        "section": SECTION, "title": TITLE, "week_start": draft["week_start"], "week_end": draft["week_end"],
        "blocks": numbered(blocks), "pieces_found": len(sectors), "pieces_expected": len(SECTOR_BRIEFS),
        "shortfall": len(SECTOR_BRIEFS) - len(sectors), "warnings": list(draft["warnings"]) + list(reits["warnings"]),
    }
    if chart is not None:   # where the Word export prints it: after the REITs paragraph, as the issue does
        content["chart_notes"] = [reit_chart.CAPTION]
        content["chart_after"] = {"reits_prices": [reit_chart.CAPTION]}
    return content


def build_real_estate_review(
    provider: Optional[NarrativeProvider] = None,
    today: Optional[date] = None,
    fetch_reits: Callable[[Optional[date]], dict[str, Any]] = fetcher.fetch_reits,
    on_event: Optional[Observer] = None,
    db_path: Optional[Any] = None,
    fetch_previous_issue: Callable[[date], Any] = lambda day: issues.find_previous_issue(day),
) -> CoordinatorReview:
    """Read the confirmed snips and the Ibuka summary, draft, check; return the review.  Provider and fetch errors propagate.

    ``on_event`` (common/run_events.py) is told each step as it happens.
    """
    if provider is None and (os.environ.get("CYTONN_LLM_PROVIDER") or "").strip().lower() != "bedrock":
        raise RuntimeError(NEEDS_BEDROCK)   # the other providers search the web themselves, which this section does not do
    today = today or date.today()
    friday = latest_friday(today)
    reits = fetch_source(on_event, fetcher.SOURCE_NAME, fetch_reits, today)
    have = {b.id for b in SECTOR_BRIEFS if source_store.list_for(b.label, friday)}   # confirmed snips and the analyst's article links
    approved, warnings = None, []
    try:
        approved = review_store.load_latest_review(SECTION, report_type="weekly", db_path=db_path, approved_only=True)
    except Exception as exc:  # noqa: BLE001 - a lookup that fails goes on to the previous issue, and says so
        log.warning("the approved Real Estate review could not be read for the standing text: %s", type(exc).__name__)
        warnings.append("The approved Real Estate review could not be read, so the standing text is looked for in the previous issue.")
    issue = try_fetch(on_event, "Previous issue on cytonnreport.com", fetch_previous_issue, friday, problems=warnings)
    try:   # an uploaded snip the draft will not read is said before the draft starts; drafting goes ahead either way
        warnings += snips.problems(friday)
    except snips.SnipError as exc:
        warnings.append(str(exc))
    drafting = [r for b in SECTOR_BRIEFS if b.id in have for r in (industry_briefs(friday) if b.id == "industry" else [b])]
    draft = draft_pieces(drafting, len(drafting), provider=provider or get_narrative_provider(), today=today, on_event=on_event)
    draft["warnings"] = warnings + draft["warnings"]
    chart_files: dict[str, dict[str, bytes]] = {}
    content = compose(draft, reits, standing_block(approved, issue), have, friday, chart_files, printed_totals(issue))
    report_blocks(on_event, content)
    review = build_review(content, check_section(content, on_event))
    attach_chart_files(review, chart_files)   # written under the run id once the review is saved
    return review
