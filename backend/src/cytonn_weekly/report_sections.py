"""Every report type's sections as the review screen sees them: which can be drafted, and how.

Each section is still its own independently drafted, independently approved
CoordinatorReview.  A review's key is (report type, period, section slug), so the same
slug in two report types (the weekly "fixed_income" and the Q3'2026 "fixed_income") is
two different reviews.  This registry only says, per report type and slug: the display
title, whether a draft can run today (and if not, what blocks it), whether the
analyst must supply a topic or text, the steps a run takes, the real report's own
subsection headings and charts, and the function that builds the review.

Orders are the real reports' own (CLAUDE.md, "Report types", records where each was read):

* weekly: Fixed Income, Equities, Real Estate, Digital Payments Weekly Highlights, Focus of
  the Week, as #38.2026 orders them (``SECTIONS`` and ``BY_SLUG`` are this list).  Fixed
  Income and Equities are worked out from the week's uploaded inputs (weekly/inputs.py) and
  published sources.  Company Updates is written by the CT team after the exported document
  is received, so no report has that section.
* quarterly and half_year: Executive Summary, Global Markets Review,
  Sub-Saharan Africa Region Review, Kenya Macro Economic Review, Fixed Income, Equities,
  Real Estate, Digital Payments.
* annual: the same without Digital Payments, which first ran in May 2026, after FY'2025.
* monthly: Fixed Income, Equities, Real Estate, Digital Payments, as the October
  2026 Monthly (issue 897) orders them; no Focus of the Week.  Stage 1: every section is a stub.  Stage 2 (2 Dec 2026): Fixed
  Income is built from the weekly builder for the Monthly's Friday plus the month's stubs; the others are still stubs.
* companion: one per verified kind, each section of it a stub (periodic/companion.py).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Callable, Optional, Union

from cytonn_weekly import db
from cytonn_weekly.common.run_events import Observer
from cytonn_weekly.review.model import CoordinatorReview
from cytonn_weekly.report_types import ANNUAL, COMPANION, HALF_YEAR, MONTHLY, QUARTERLY, WEEKLY


@dataclass(frozen=True)
class DraftContext:
    """What one draft run is for: the report and period, and anything the analyst supplied."""

    report_type: str = WEEKLY
    period: str = ""
    topic: Optional[str] = None     # Focus of the Week
    sections: tuple[str, ...] = ()  # Focus of the Week: its section titles, cleaned; empty means the model proposes them
    db_path: Optional[Union[Path, str]] = None  # Executive Summary reads the approved sections from here
    today: Optional[date] = None
    # Told each real step of the run (common/run_events.py).  None, the default, is a plain draft.
    on_event: Optional[Observer] = None
    # The Friday a weekly report's week ends on, when its period names one ("Week ending
    # 2026-10-02"); None means the latest week that has ended.
    week_ending: Optional[date] = None
    # Where the weekly inputs are kept, when it is not the default under the data directory (tests).
    inputs_root: Optional[Union[Path, str]] = None


@dataclass(frozen=True)
class SectionSpec:
    slug: str
    title: str
    available: bool
    steps: tuple[tuple[str, str], ...] = ()
    needs_topic: bool = False
    reason: str = ""            # unavailable only: what blocks a draft
    unblock: str = ""           # unavailable only: what would unblock it
    built_parts: tuple[str, ...] = field(default_factory=tuple)  # unavailable only: what already exists
    build: Optional[Callable[[DraftContext], CoordinatorReview]] = None
    requires_approved: bool = False  # Executive Summary: composed from the other sections once approved
    subsections: tuple[str, ...] = ()  # the real issue's own headings for this section, verbatim
    charts: tuple[str, ...] = ()       # the real issue's charts, which the tool does not draw


# ---------------------------------------------------------------------------
# Weekly
# ---------------------------------------------------------------------------

def _observer(ctx: DraftContext) -> dict[str, Any]:
    """``on_event`` as a keyword argument, only when the run has an observer: an unobserved draft
    calls its builder exactly as it always did."""
    return {} if ctx.on_event is None else {"on_event": ctx.on_event}


def _week(ctx: DraftContext) -> dict[str, Any]:
    """``week_ending`` as a keyword argument, only when the period names a week."""
    return {} if ctx.week_ending is None else {"week_ending": ctx.week_ending}


def _inputs(ctx: DraftContext) -> dict[str, Any]:
    """``week_ending`` and ``inputs_root`` for the sections worked out from the week's uploaded inputs."""
    return {**_week(ctx), **({} if ctx.inputs_root is None else {"inputs_root": ctx.inputs_root})}


def _as_of(ctx: DraftContext) -> dict[str, Any]:
    """``today`` set to the week's Friday, only when the period names a week, so Real Estate, Digital
    Payments and Focus search and fetch for that week instead of the seven days ending today.
    (Digital Payments' forward P/E is still Yahoo's current consensus: it has no history.)"""
    return {} if ctx.week_ending is None else {"today": ctx.week_ending}


def _table_as_at(ctx: DraftContext) -> dict[str, Any]:
    """``as_at`` for a Digital Payments table, only in a week whose Friday was a market holiday (or whose as-at date was set)."""
    if ctx.week_ending is None:
        return {}
    from cytonn_weekly.weekly.inputs import WeeklyInputs
    from cytonn_weekly.weekly.week import Week

    as_at = WeeklyInputs(Week(ctx.week_ending), ctx.inputs_root).week.as_at
    return {} if as_at == ctx.week_ending else {"as_at": as_at}


def _digital_payments(ctx: DraftContext) -> CoordinatorReview:
    from cytonn_weekly.digital_payments.review_run import build_digital_payments_review

    book = {}
    if ctx.week_ending is not None:
        from cytonn_weekly.weekly.inputs import WeeklyInputs
        from cytonn_weekly.weekly.week import Week

        found = WeeklyInputs(Week(ctx.week_ending), ctx.inputs_root).dp_book
        book = {} if found is None else {"workbook": found}
    previous = {}
    if ctx.week_ending is not None:   # the previous issue's average P/E, for the outlook's week-on-week comparison
        from cytonn_weekly.weekly.previous_issue import find_previous_issue
        previous = {"previous_issue": find_previous_issue}
    return build_digital_payments_review(**_as_of(ctx), **_table_as_at(ctx), **_observer(ctx), **book, **previous)


def _fixed_income(ctx: DraftContext) -> CoordinatorReview:
    from cytonn_weekly.fixed_income import weekly

    return weekly.build_fixed_income_review(**_inputs(ctx), **_observer(ctx), tbill_chart=True)


def _equities(ctx: DraftContext) -> CoordinatorReview:
    from cytonn_weekly.equities import weekly

    return weekly.build_equities_weekly_review(**_inputs(ctx), **_observer(ctx))


def _real_estate(ctx: DraftContext) -> CoordinatorReview:
    from cytonn_weekly.real_estate.review_run import build_real_estate_review

    return build_real_estate_review(**_as_of(ctx), **_observer(ctx), db_path=ctx.db_path)


def _focus(ctx: DraftContext) -> CoordinatorReview:
    from cytonn_weekly.focus.review_run import build_focus_review

    titles = {"sections": ctx.sections} if ctx.sections else {}   # left out when none were typed, like the other optional inputs
    return build_focus_review(ctx.topic or "", **titles, **_as_of(ctx), **_observer(ctx))


_YOUR_REVIEW = ("Your review", "You resolve each item, then approve or reject the whole section.")

_INPUTS_CHECK = ("Check", "Every figure is worked out again from its inputs and must match. A figure that rests on a "
                 "typed workbook cell is marked analyst input, never clean.")

# The weekly's own headings and charts, read from #38.2026 (the builders hold the same lists).
_FI_SUBSECTIONS = ("Money Markets, T-Bills Primary Auction:", "T-Bonds Primary Market:", "Money Market Performance:",
                   "Liquidity:", "Kenya Eurobonds:", "Kenya Shilling:", "Weekly Highlights")
_FI_CHARTS = (
    "The chart below shows the yield growth rate for the 91-day paper over the last year",
    "The chart below shows the performance of the 91-day, 182-day and 364-day papers over the last two years",
    "The chart below compares the overall average T-bill subscription rates obtained in 2023, 2024, 2025 and 2026 Year-to-date (YTD)",
    "Money market yields (uncaptioned chart under the Money Market Performance paragraph)",
    "The chart below shows the interbank rates in the market over the years",
    "The chart below summarizes the evolution of Kenya's months of import cover over the last two years",
)
_EQ_SUBSECTIONS = ("Market Performance:", "Universe of Coverage:", "Weekly highlights", "Listed banks and insurers")
_EQ_CHARTS = ("The charts below indicate the historical P/E and dividend yields of the market (P/E chart)",
              "The charts below indicate the historical P/E and dividend yields of the market (dividend yield chart)")

SECTIONS: tuple[SectionSpec, ...] = (
    SectionSpec(
        slug="fixed_income", title="Fixed Income", available=True, build=_fixed_income,
        subsections=_FI_SUBSECTIONS, charts=_FI_CHARTS,
        steps=(
            ("This week's inputs", "The CBK Weekly Bulletin (fetched from CBK if you have not uploaded it) and the analysts' own "
                                   "figures: typed under Weekly analyst inputs, or read from the fixed income workbook if it "
                                   "is uploaded. A missing input leaves its part marked unavailable; nothing is filled in."),
            ("Fetch", "CBK's Treasury bond results and daily US dollar rates, and the previous issue for the carried-forward text."),
            ("Work out", "T-bills, T-bonds, money markets, liquidity, Eurobonds, the shilling and net domestic borrowing, "
                         "each figure with the inputs it was made from."),
            ("Draft highlights", "Up to two monetary, fiscal and market stories from the week, each with its source."),
            _INPUTS_CHECK, _YOUR_REVIEW,
        ),
    ),
    SectionSpec(
        slug="equities", title="Equities", available=True, build=_equities,
        subsections=_EQ_SUBSECTIONS, charts=_EQ_CHARTS,
        steps=(
            ("This week's inputs", "KCB IB's weekly and daily trading reports and the analysts' own figures: typed under "
                                   "Weekly analyst inputs, or read from the equities workbook if it is uploaded. A missing "
                                   "input leaves its part marked unavailable; nothing is filled in."),
            ("Fetch", "The NSE daily price list for the two Fridays and the year's first trading day (read by OCR, for the "
                      "NSE 10 and the Banking index), and CBK's daily US dollar rates."),
            ("Work out", "Index moves, large-cap movers, turnover and foreign flows in USD, valuation, and the Universe "
                         "of Coverage table."),
            ("Draft highlights", "Up to three NSE company and regulatory stories from the week, each with its source."),
            ("Listed banks and insurers", "With the production model, each company with a website set in equities/companies.json is "
                                          "searched on that site alone for the week (one search, two pages at most) and written up "
                                          "from its own pages. A company with no website set is listed as not searched, and one "
                                          "with nothing this week is only named in the notes."),
            _INPUTS_CHECK, _YOUR_REVIEW,
        ),
    ),
    SectionSpec(
        slug="real_estate", title="Real Estate", available=True, build=_real_estate,
        subsections=("Industry reports", "Residential sector", "Land", "Hospitality and Tourism", "Mixed-use developments",
                     "Infrastructure", "REITs"),
        steps=(
            ("Your snips", "You upload magazine snips under Industry reports, Residential sector, Land, Hospitality and Tourism, "
                           "Mixed-use developments and Infrastructure, read each, fix its text and confirm it. Nothing is "
                           "searched for this section."),
            ("Draft sectors", "Each sector with a confirmed snip is written from that sector's snips alone; one without is left out and named."),
            ("Fetch REITs", "Acorn D-REIT, Acorn I-REIT and ILAM Fahari prices from the NSE Ibuka weekly PDF; the standing REITs "
                            "text is carried from the last saved review."),
            ("Check", "REIT figures exact-matched to the PDF; every claim's quote found word for word in its snip; every outlook "
                      "sentence must rest on a claim."),
            _YOUR_REVIEW,
        ),
    ),
    SectionSpec(
        slug="digital_payments", title="Digital Payments", available=True, build=_digital_payments,
        steps=(
            ("Fetch prices", "Share prices for the seven tracked companies, from Yahoo Finance."),
            ("Draft highlights", "Four highlights from company investor pages, each with its source."),
            ("Exact-match check", "Every table figure compared with its source. No tolerance band."),
            _YOUR_REVIEW,
        ),
    ),
    SectionSpec(
        slug="focus", title="Focus of the Week", available=True, needs_topic=True, build=_focus,
        steps=(
            ("Your topic", "You choose this week's theme; the tool never picks it."),
            ("Research", "Research notes for each section, only findings with a quote from a supplied source. The tool writes no Focus text; you write it."),
            ("Check", "Each finding's figures matched to the text it cites."),
            _YOUR_REVIEW,
        ),
    ),
)

BY_SLUG = {s.slug: s for s in SECTIONS}

# ---------------------------------------------------------------------------
# Markets Reviews (quarterly, half-year, annual)
# ---------------------------------------------------------------------------


def _periodic(module: str, function: str) -> Callable[[DraftContext], CoordinatorReview]:
    """A build that imports its periodic module only when a draft runs (tests replace the function)."""

    def build(ctx: DraftContext) -> CoordinatorReview:
        import importlib

        from cytonn_weekly.periodic.common import PeriodContext

        mod = importlib.import_module(f"cytonn_weekly.periodic.{module}")
        pctx = PeriodContext.of(ctx.report_type, ctx.period, today=ctx.today, db_path=ctx.db_path)
        return getattr(mod, function)(pctx, **_observer(ctx))

    return build


_CHECK = ("Check", "Every table figure exact-matched to its source; every drafted figure matched to the text it cites.")
_STUBS_STEP = ("Mark what is missing", "Each part of the real section the tool cannot produce is listed for you to acknowledge, "
               "with why and what would unblock it.")

# The real issues' own headings, verbatim (curly apostrophes as printed), per type.
_SUBSECTIONS: dict[str, dict[str, tuple[str, ...]]] = {
    QUARTERLY: {
        "executive_summary": ("Global Markets Review:", "Sub-Saharan Africa Regional Review:", "Kenya Macroeconomic Review:",
                              "Fixed Income:", "Equities:", "Real Estate:", "Digital Payments:"),
        "global_markets": ("Global Economic Growth:", "Global Commodities Market Performance:",
                           "Global Equities Market Performance:"),
        "ssa": ("Currency Performance:", "African Eurobonds:", "Equities Market Performance:",
                "Global Markets and Sub-Saharan Africa Performance Summary and Outlook"),
        "kenya_macro": ("(GDP, with the Kenya 2026 Growth Projections table)",
                        "Stanbic Bank’s August 2026 Purchasing Manager’s Index (PMI)", "Inflation:",
                        "September 2026 Inflation", "The Kenyan Shilling:", "Monetary Policy:", "Fiscal Policy:"),
        "fixed_income": ("(T-bills over the quarter and the week)", "Primary T-Bond Auctions in H1’2026 [sic, the table is Q3]",
                         "Secondary Bond Market Activity:", "Bond Turnover:", "Yield Curve:", "Money Market Performance",
                         "Liquidity:", "Kenya Eurobonds:", "Weekly Highlights", "Q3’2026 Notable Highlights:"),
        "equities": ("Market Performance:", "Universe of Coverage:", "Kenyan Q3’2026 Equities Outlook",
                     "Notable Highlights in Q3’2026 include:"),
        "real_estate": ("(GDP contribution, initiatives, construction financing)", "Sectoral Market Performance",
                        "Industry Report", "July Leading Economic Indicators (LEI)", "Residential Sector",
                        "Detached Units Performance", "Apartments Performance", "Commercial Office Sector",
                        "Retail Sector", "Hospitality Sector", "Land Sector", "Infrastructure Sector",
                        "Real Estate Investments Trusts (REITs)", "Real Estate Performance Summary and Outlook"),
        "digital_payments": ("I to IV: the week's highlights (Visa, Mastercard, American Express, PayPal)",
                             "Digital Payments Stock Performance",
                             "Other notable digital payments sector highlights during the month of September 2026"),
    },
    HALF_YEAR: {
        "executive_summary": ("Global Markets Review:", "Sub-Saharan Africa Regional Review:", "Kenya Macroeconomic Review:",
                              "Fixed Income:", "Equities:", "Real Estate:", "Digital Payments:"),
        "global_markets": ("Global Economic Growth:", "Global Commodities Market Performance:",
                           "Global Equities Market Performance:"),
        "ssa": ("Currency Performance:", "African Eurobonds:", "Equities Market Performance:",
                "Global Markets and Sub-Saharan Africa Performance Summary and Outlook"),
        "kenya_macro": ("Kenya Macro Economic Review (GDP, with the Kenya 2026 Growth Projections table)",
                        "Stanbic Bank’s May 2026 Purchasing Manager’s Index (PMI)", "Inflation:",
                        "June 2026 Inflation", "The Kenyan Shilling:", "Monetary Policy:", "Fiscal Policy:"),
        "fixed_income": ("(T-bills over the half and the week)", "Primary T-Bond Auctions in H1’2026",
                         "Secondary Bond Market Activity:", "Bond Turnover:", "Yield Curve:", "Money Market Performance",
                         "Liquidity:", "Kenya Eurobonds:", "Q2’2026 Notable Highlights:"),
        "equities": ("Market Performance:", "Universe of Coverage:", "Weekly Highlights",
                     "Kenyan Q3’2026 Equities Outlook", "Q2’2026 Notable Highlights:"),
        "real_estate": ("(GDP contribution, initiatives, construction financing)", "Sectoral Market Performance",
                        "Industry Report", "Residential Sector", "Detached Units Performance", "Apartments Performance",
                        "Commercial Office Sector", "Retail Sector", "Hospitality Sector", "Land Sector",
                        "Infrastructure Sector", "Real Estate Investments Trusts (REITs)",
                        "Real Estate Performance Summary and Outlook"),
        "digital_payments": ("The week's highlights", "Digital Payments Stock Performance",
                             "Other notable digital payments sector highlights during H1’2026 Include:"),
    },
    ANNUAL: {
        "executive_summary": ("Global Markets Review:", "Sub-Saharan Africa Regional Review:", "Kenya Macro Economic Review:",
                              "Fixed Income:", "Equities:", "Real Estate:"),
        "global_markets": ("Global Economic Growth:", "Global Commodities Market Performance:",
                           "Global Equities Market Performance:"),
        "ssa": ("Currency Performance", "African Eurobonds:", "Equities Market Performance:"),
        "kenya_macro": ("Economic Growth:", "Kenyan Shilling:", "Inflation:", "December 2025 Inflation",
                        "Monetary Policy:", "2025 Key Highlights:", "FY’2025/2026 National Budget",
                        "Credit Facilities Extended to Kenya", "FY’2024/2025 KRA Revenue Performance",
                        "Balance of Payments", "Current account", "Credit Ratings",
                        "2025 Returns by Various Asset Classes:", "Macro-Economic & Business Environment Outlook (table)"),
        "fixed_income": ("T-Bills & T-Bonds Primary Auction:", "Primary T-Bond Auctions in FY’2025",
                         "Secondary Bond Market Activity:", "Money Market Performance:", "Liquidity:", "Kenya Eurobonds:"),
        "equities": ("Market Performance", "2025 Key Highlights", "I. Banking Sector Earnings",
                     "II. Insurance Sector Earnings", "Other Key Results", "III. Listings and Suspensions",
                     "IV. Liquidations", "V. Legislation and 0ther Developments [sic]",
                     "VI. Share Purchase and Consolidation", "Universe of coverage:"),
        "real_estate": ("(GDP contribution, initiatives, rental yields summary)", "Sectoral Market Performance",
                        "I. Residential Sector (A. Detached Units Performance, B. Apartments Performance)",
                        "II. Commercial Office Sector", "III. Retail Sector", "IV. Hospitality Sector",
                        "V. Mixed-Use Developments (MUDs)", "VI. Land Sector", "VII. Infrastructure Sector",
                        "VIII. Industrial Sector", "IX. Real Estate Investments Trusts (REITs)",
                        "Real Estate Performance Summary and Outlook"),
    },
}

_SSA_TITLE = {QUARTERLY: "Sub-Saharan Africa Region Review", HALF_YEAR: "Sub-Saharan Africa Region Review",
              ANNUAL: "Sub-Saharan Africa Regional Review"}


def _charts(module: str, report_type: str) -> tuple[str, ...]:
    import importlib

    return tuple(getattr(importlib.import_module(f"cytonn_weekly.periodic.{module}"), "CHARTS", {}).get(report_type, ()))


def _periodic_sections(report_type: str) -> tuple[SectionSpec, ...]:
    subs = _SUBSECTIONS[report_type]
    span = {QUARTERLY: "quarter", HALF_YEAR: "half-year", ANNUAL: "year"}[report_type]

    def spec(slug: str, title: str, module: str, function: str, steps: tuple[tuple[str, str], ...], **kw) -> SectionSpec:
        return SectionSpec(slug=slug, title=title, available=True, build=_periodic(module, function),
                           steps=steps + (_YOUR_REVIEW,), subsections=subs[slug], charts=_charts(module, report_type),
                           **kw)

    out = [
        spec("executive_summary", "Executive Summary", "executive_summary", "build_executive_summary_review", (
            ("Wait for approvals", "Every other drafted section of this report and period must be approved first."),
            ("Compose", "Each approved section's lead piece, carried verbatim with its sources. Nothing new is written."),
            ("Check", "The carried figures are matched to their cited text again."),
        ), requires_approved=True),
        spec("global_markets", "Global Markets Review", "global_markets", "build_global_markets_review", (
            ("Draft", f"Global growth (World Bank, IMF), commodities and equities over the {span}, every claim cited."),
            _CHECK,
        )),
        spec("ssa", _SSA_TITLE[report_type], "ssa", "build_ssa_review", (
            ("Draft", "The region's growth outlook and the period's Eurobond issues, every claim cited."),
            _STUBS_STEP, _CHECK,
        )),
        spec("kenya_macro", "Kenya Macro Economic Review", "kenya_macro", "build_kenya_macro_review", (
            ("Fetch", "KNBS's CPI release for the period's last month: the Major Inflation Changes table."),
            ("Draft", "GDP, inflation, the shilling, monetary and fiscal policy, every claim cited (KNBS, CBK, Treasury first)."),
            _STUBS_STEP, _CHECK,
        )),
        spec("fixed_income", "Fixed Income", "fixed_income", "build_fixed_income_review", (
            ("Fetch", f"Every CBK T-bond auction result of the {span} and of the same {span} a year earlier: the Bond Issuances table."),
            ("Draft", "The period's notable highlights (MPC, government borrowing), every claim cited."),
            _STUBS_STEP, _CHECK,
        )),
        spec("equities", "Equities", "equities", "build_equities_review", (
            ("Fetch", "NSE index levels with the week's and the year's moves, from afx.kwayisi.org."),
            ("Draft", f"Up to three of the {span}'s listed-company, banking and regulatory highlights, every claim cited."),
            _STUBS_STEP, _CHECK,
        )),
        spec("real_estate", "Real Estate", "real_estate", "build_real_estate_review", (
            ("Draft", f"The sector overview and up to four sectors' developments over the {span}, every claim cited."),
            ("Fetch REITs", "Acorn D-REIT, Acorn I-REIT and ILAM Fahari from the latest NSE Ibuka weekly PDF."),
            _STUBS_STEP, _CHECK,
        )),
    ]
    if report_type != ANNUAL:
        out.append(spec("digital_payments", "Digital Payments", "digital_payments", "build_digital_payments_review", (
            ("Draft the week", "The week's four highlights, as in the weekly report, from company investor pages."),
            ("Fetch prices", f"The seven companies' prices, including the {span}'s start and end, from Yahoo Finance."),
            ("Draft the month", "Other notable digital payments sector highlights, every claim cited."),
            _CHECK,
        )))
    return tuple(out)


# ---------------------------------------------------------------------------
# Cytonn Monthly
# ---------------------------------------------------------------------------

# Headings as printed in the October 2026 Monthly (issue 897), checked against 886 (August) and 881 (July) on 2026-11-03.
# "optional" marks a part not in all three; a part in brackets has no heading of its own.
_MONTHLY_SUBSECTIONS = {
    "fixed_income": (
        "Money Markets, T-Bills Primary Auction:",
        "T-bonds Primary Market (with the Bond Issuances table for the previous and the current month)",
        "Secondary Bond Market:", "Money Market Performance: (with the money market fund table)", "Liquidity:",
        "Kenya Eurobonds: (with its table)", "Kenya Shilling:", "Weekly Highlights",
        "<Month> Inflation Highlight (with the Major Inflation Changes table)",
        "Stanbic Bank’s <Month> Purchasing Manager’s Index (PMI) (optional: in 886)",
        "Notable Monthly Highlights:", "[closing outlook paragraph]",
    ),
    "equities": (
        "Market Performance:", "Universe of Coverage: (with its table)", "Weekly Highlights (optional: in 897 and 881)",
        "[company notes with their own tables, optional: Quickmart PLC shareholder allocation update in 897, "
        "Centum Investments Company PLC FY’2026 Financial Performance in 881]",
        "Notable highlights for <month>: (881 heads it Notable Monthly Highlights)", "[closing outlook paragraph]",
    ),
    "real_estate": (
        "Industry Report (with the Notable Industry Reports During the Month table; optional: not in 881)",
        "Residential sector (optional: not in 881)", "Industrial sector (optional: in 897)",
        "Hospitality Sector (optional: not in 886)", "Infrastructure Sector", "Land Sector (optional: in 897)",
        "Mixed-Use Development Sector (optional: in 886)",
        "Real Estate Investments Trusts (distribution and results tables, optional)", "REITs Weekly Performance",
        "[an outlook line for each sector]",
    ),
    "digital_payments": (
        "[four company highlights, each under its own headline]",
        "Digital Payments Financial Results (with its table; optional: in 897)",
        "Digital Payments Stock Performance (with its table: a previous month-end price column and m/m)",
        "Notable highlights for <month>: (optional: in 897)", "[closing outlook paragraph]",
    ),
}

# None of the three issues gives a chart a caption or alt text, so the titles are unknown and none is made up.
_MONTHLY_CHARTS = {
    "fixed_income": ("9 chart images in the October 2026 Monthly (issue 897); their titles are unknown: the issue gives "
                     "them no caption or alt text",),
    "equities": ("2 chart images in the October 2026 Monthly (issue 897); their titles are unknown. In 881 they follow "
                 "the lead-in to the market's historical P/E and dividend yield charts",),
    "real_estate": ("No chart images in the October 2026 Monthly (issue 897)",),
    "digital_payments": ("No chart images in the October 2026 Monthly (issue 897)",),
}

# (slug, title, reason, open question, what already exists)
_MONTHLY_STUBS = (
    ("fixed_income", "Fixed Income",
     "The monthly T-bill and T-bond averages, the two-month Bond Issuances table, the secondary market, liquidity and "
     "the inflation table are not built for a month.",
     "The fixed income team confirming which auctions count for the month (auction or value date) and how the month's "
     "average yield is taken, where the month's liquidity figures come from, and which publication the secondary "
     "market figures are read from.",
     ("The weekly money market fund table, Eurobond table and shilling paragraphs",
      "The Markets Reviews' Bond Issuances table, for any start and end date",
      "The Markets Reviews' Major Inflation Changes table from KNBS's CPI release")),
    ("equities", "Equities",
     "The month's index moves and the month-start levels are not built.",
     "A source for the index levels at the previous month-end, and the team confirming whether m/m runs from month-end "
     "to month-end or to the report Friday.",
     ("The weekly Universe of Coverage table, with its w/w, m/m and YTD columns",)),
    ("real_estate", "Real Estate",
     "The month round-up, the industry report table and the REIT results tables have no verified source.",
     "The team naming the documents behind the industry report table and the REIT results tables, and whether they "
     "appear every month.",
     ("The NSE Ibuka REIT prices of the weekly",)),
    ("digital_payments", "Digital Payments",
     "The financial results table and the previous month-end price column have no confirmed source or metrics.",
     "The team confirming which metrics and filings the Financial Results table uses and whether it runs every month, "
     "and the date the previous month-end price and m/m are taken from.",
     ("The weekly stock table and its four highlights",)),
)


def _monthly_fixed_income(ctx: DraftContext) -> CoordinatorReview:
    from cytonn_weekly.periodic.monthly_fixed_income import build_monthly_fixed_income_review

    extra = {**({} if ctx.inputs_root is None else {"inputs_root": ctx.inputs_root}), **({} if ctx.today is None else {"today": ctx.today})}
    return build_monthly_fixed_income_review(ctx.period, **_observer(ctx), **extra)


_MONTHLY_FI_STEPS = (
    ("The weekly's inputs", "The Monthly's weekly parts are those of the Friday before it goes out, so the inputs are that week's: the "
                            "CBK Weekly Bulletin and the analysts' own figures typed under Weekly analyst inputs (or read from the fixed "
                            "income workbook). A missing input leaves its part marked unavailable; nothing is filled in."),
    ("Work out", "The weekly's T-bills, T-bonds, money market, liquidity, Eurobonds and shilling for that Friday, with the three T-bill "
                 "charts, the money market chart and the interbank and import cover charts."),
    ("Mark what is missing", "The month's T-bill and T-bond averages, the Bond Issuances table, the secondary market, the inflation "
                             "highlight, the MPC note and the notable highlights are listed for you to acknowledge, with why and what "
                             "would unblock each."),
    _INPUTS_CHECK, _YOUR_REVIEW,
)


def _monthly_sections() -> tuple[SectionSpec, ...]:
    """Stage 2: Fixed Income is built from the weekly builder for the Monthly's Friday plus the month's stubs; the other sections are
    still explicit stubs with their reason, open question and chart checklist."""
    out = []
    for slug, title, reason, unblock, built in _MONTHLY_STUBS:
        if slug == "fixed_income":
            out.append(SectionSpec(slug=slug, title=title, available=True, build=_monthly_fixed_income, steps=_MONTHLY_FI_STEPS,
                                   subsections=_MONTHLY_SUBSECTIONS[slug], charts=_MONTHLY_CHARTS[slug]))
        else:
            out.append(SectionSpec(slug=slug, title=title, available=False, reason=reason, unblock=unblock, built_parts=built,
                                   subsections=_MONTHLY_SUBSECTIONS[slug], charts=_MONTHLY_CHARTS[slug]))
    return tuple(out)


# ---------------------------------------------------------------------------
# Companion research reports
# ---------------------------------------------------------------------------


def _companion_sections(kind: str) -> tuple[SectionSpec, ...]:
    from cytonn_weekly.periodic import companion

    k = companion.BY_KIND[kind]
    return tuple(
        SectionSpec(slug=f"{kind}.section_{n + 1}", title=title, available=False, reason=companion.BLOCKED_REASON,
                    unblock=companion.UNBLOCK, built_parts=companion.BUILT_PARTS)
        for n, title in enumerate(k.sections)
    )


def companion_kinds() -> list[dict[str, Any]]:
    from cytonn_weekly.periodic import companion

    return [{"slug": k.slug, "title": k.title, "issue": k.issue, "published": k.published} for k in companion.KINDS]


# ---------------------------------------------------------------------------
# Lookup
# ---------------------------------------------------------------------------

_REGISTRY: dict[str, tuple[SectionSpec, ...]] = {WEEKLY: SECTIONS, MONTHLY: _monthly_sections()}


def sections_for(report_type: str, kind: Optional[str] = None) -> tuple[SectionSpec, ...]:
    """The report type's sections in report order (a companion report's: that kind's).  KeyError if unknown."""
    if report_type == COMPANION:
        if not kind:
            return ()
        return _companion_sections(kind)
    if report_type not in _REGISTRY:
        if report_type not in (QUARTERLY, HALF_YEAR, ANNUAL):
            raise KeyError(f"unknown report type {report_type!r}")
        _REGISTRY[report_type] = _periodic_sections(report_type)
    return _REGISTRY[report_type]


def spec_for(report_type: str, slug: str, kind: Optional[str] = None) -> Optional[SectionSpec]:
    if report_type == COMPANION and not kind and "." in slug:
        kind = slug.split(".", 1)[0]
    return next((s for s in sections_for(report_type, kind) if s.slug == slug), None)


def latest_runs(db_path: Optional[Union[Path, str]] = None, report_type: str = WEEKLY,
                period: str = "") -> dict[str, dict[str, Any]]:
    """{slug: {run_id, run_date, decision, decided_at}}: each section's newest review of this report and period.

    The defaults (weekly, no period label) are the reviews saved before report types existed.
    """
    conn = db.open_db(db_path)
    try:
        rows = conn.execute(
            "SELECT r.section, r.run_id, r.run_date, r.decision, r.decided_at FROM coordinator_reviews r "
            "JOIN (SELECT section, MAX(run_id) AS run_id FROM coordinator_reviews "
            "      WHERE report_type = ? AND period = ? GROUP BY section) m "
            "ON r.run_id = m.run_id",
            (report_type, period),
        ).fetchall()
    finally:
        conn.close()
    return {r["section"]: {k: r[k] for k in ("run_id", "run_date", "decision", "decided_at")} for r in rows}


def report_periods(db_path: Optional[Union[Path, str]] = None, report_type: str = WEEKLY) -> list[str]:
    """Every period label this report type has a saved review under."""
    conn = db.open_db(db_path)
    try:
        rows = conn.execute("SELECT DISTINCT period FROM coordinator_reviews WHERE report_type = ?", (report_type,)).fetchall()
    finally:
        conn.close()
    return [r["period"] for r in rows]


def is_this_week(run_date: str, today: Optional[date] = None) -> bool:
    """A run from the last seven days counts as this week's (the report goes out weekly)."""
    today = today or date.today()
    return date.fromisoformat(run_date) > today - timedelta(days=7)


def is_current(report_type: str, period: str, run_date: str, today: Optional[date] = None) -> bool:
    """Whether a section's newest run is the one to resume.

    An unlabelled weekly run is current while it is this week's; a run labelled with a
    period (any type) is that period's by definition, since lookups are per period.
    """
    if report_type == WEEKLY and not period:
        return is_this_week(run_date, today)
    return True


def section_slug(review: CoordinatorReview) -> str:
    """The slug a review's content belongs to; Digital Payments content predates the slug field."""
    return review.section.get("section") or "digital_payments"
