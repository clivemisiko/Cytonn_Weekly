"""A chart's series read from the history store, not from a workbook.  No drawing, no review items.

The T-bill charts are drawn from CBK's results, which ``history/tbills.py`` keeps in the store (one confirmed point per
auction and tenor).  ``read_store_series`` returns the lines of one chart for a report week, with the same ``Defect`` the
workbook charts use, so the block and the review can treat both alike.  It never repairs or invents a point.

* Only confirmed points are read (a figure waiting for confirmation is not a chart's).
* The window is the one the published charts use: from the first of the report week's month, the spec's years earlier.
* A point dated after the week's value-date window (the Friday after the report Friday) is not read, so a replay of an
  earlier week is the same chart it was then, and the backfill's later points do not leak in.
* Blocking (the chart is not drawn): a tenor with no points, too few points, a newest point older than this week's auctions
  (``stale``).  Not blocking: a gap between two points longer than ``max_gap_days`` (listed by date) and lines that do not
  share their dates.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Optional, Union

from cytonn_weekly.charts.series import Defect
from cytonn_weekly.history import store

STALE, SERIES_DEFECT = "stale", "series_defect"
LISTED = 8   # dates named in a defect's text; the full list stays in ``cells``


@dataclass(frozen=True)
class StoreSpec:
    id: str
    title: str                      # short name in the review
    caption: str                    # as listed in the section's CHARTS, so the Word export can place it
    key: str                        # the history series, "fi.tbill.yield"
    subjects: tuple[str, ...]       # one line each, in drawing order
    unit: str                       # "pct": values are percentage points as CBK prints them
    window_years: int               # the picture starts on the first of the week's month, this many years earlier
    name: str = ""                  # the published chart's own name, after "Cytonn Report: "
    max_gap_days: int = 10          # weekly points: more than this between two is a gap
    min_points: int = 52            # a line with fewer is not a chart
    decimals: int = 2               # display precision of the quoted figures
    label_decimals: int = 1         # display precision of the end labels on the picture, as the published chart prints them
    chart: str = "lines"            # "lines": one line per subject; "monthly_change": one bar a month (``monthly_changes``);
                                    # "dual_axis": two lines on two axes; "yearly_bars": one bar a tenor and year (``yearly_averages``);
                                    # "daily_line": one line of daily points, no legend (the interbank rate)
    bars: int = 0                   # monthly_change: how many bars, the last being the month so far
    extra_months: int = 0           # read this many months before the window too (a change needs the month before)
    sources: tuple[tuple[str, str, str], ...] = ()   # (history key, its subject, the line's name) per line, for lines that are different series
    newest_days: int = 1            # the newest point must be dated this many days after the report Friday or later
    ceiling_days: int = 7           # no point is dated later than this many days after the report Friday
    source: str = "CBK T-bill results"   # where the points come from, as the review names it (with " (history store)")
    export_source: str = "CBK"           # the source attribution line in the Word export ("Source: CBK")
    what: str = "the average yield CBK printed in its results for one auction"   # what one point is, in the review's words


TBILL_YIELDS = StoreSpec(
    id="tbill_yields",
    title="T-bill yields chart",
    caption="The chart below shows the performance of the 91-day, 182-day and 364-day papers over the last two years",
    key="fi.tbill.yield", subjects=("91-day", "182-day", "364-day"), unit="pct", window_years=2,
    name="T-Bill Yields(%)",
)
TBILL_GROWTH = StoreSpec(
    id="tbill_growth",
    title="91-day T-bill yield growth chart",
    caption="The chart below shows the yield growth rate for the 91-day paper over the last year",
    key="fi.tbill.yield", subjects=("91-day",), unit="pct", window_years=1, extra_months=2,
    name="91-Day T-Bill Yield Growth (bps)", min_points=40, chart="monthly_change", bars=13, decimals=1,
)
IMPORT_COVER = StoreSpec(
    id="import_cover",
    title="Import cover and reserves chart",
    caption="The chart below summarizes the evolution of Kenya's months of import cover over the last two years",
    key="fi.reserves.months", subjects=("Months of import cover", "Forex reserves"), unit="multiple", window_years=2,
    name="Kenya months of import cover and Forex reserves", chart="dual_axis", decimals=1, label_decimals=1,
    sources=(("fi.reserves.months", "", "Months of import cover"), ("fi.reserves.usd_mn", "", "Forex reserves")),
    newest_days=-3, ceiling_days=0, source="CBK weekly bulletin, Table 2",
    what="the figure CBK printed in Table 2 of its weekly bulletin for one Thursday",
)
TBILL_SUBSCRIPTION = StoreSpec(
    id="tbill_subscription",
    title="T-bill subscription chart",
    caption="The chart below compares the overall average T-bill subscription rates obtained in 2023, 2024, 2025 and 2026 Year-to-date (YTD)",
    key="fi.tbill.subscription", subjects=("91-day", "182-day", "364-day"), unit="pct", window_years=3,
    name="T-Bills Subscription Rates", min_points=100, chart="yearly_bars", decimals=1,
    what="the subscription rate CBK printed in its results for one auction",
)
INTERBANK = StoreSpec(
    id="interbank",
    title="Interbank rates chart",
    caption="The chart below shows the interbank rates in the market over the years",
    key="fi.interbank.rate", subjects=("Interbank rate",), unit="pct", window_years=4,
    name="Interbank rates", min_points=800, chart="daily_line", decimals=2, label_decimals=1,
    sources=(("fi.interbank.rate", "", "Interbank rate"),),
    newest_days=-3, ceiling_days=0, source="CBK weekly bulletin, Table 3",
    what="the average interbank rate CBK printed in Table 3 of its weekly bulletin for one day",
)
STORE_SPECS = {s.id: s for s in (TBILL_YIELDS, TBILL_GROWTH, IMPORT_COVER, TBILL_SUBSCRIPTION, INTERBANK)}

# The published chart's month labels: "Sept" where the other months have three letters.
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sept", "Oct", "Nov", "Dec")


def _month_back(first: date, months: int) -> date:
    n = first.year * 12 + first.month - 1 - months
    return date(n // 12, n % 12 + 1, 1)


@dataclass(frozen=True)
class MonthBar:
    """One bar of a monthly-change chart: the month's average less the previous month's, in basis points.

    The average is over the auctions whose value date falls in the month (checked against the published chart of issue 901:
    by value date 11 of 13 bars match to the printed decimal and the other two within 0.3 bps; by auction date 6 of 13)."""

    month: date             # the first of the month
    average: Decimal        # the month's mean, in percentage points
    previous: Decimal       # the month before's mean
    count: int              # auctions in the month
    to_date: bool           # the last bar: the month so far

    @property
    def bps(self) -> Decimal:
        return (self.average - self.previous) * 100

    @property
    def label(self) -> str:
        name = MONTHS[self.month.month - 1]
        return f"{name} MTD" if self.to_date else f"{name}-{self.month:%y}"


def monthly_changes(series: StoreSeries) -> tuple[tuple[MonthBar, ...], tuple[Defect, ...]]:
    """The bars of a monthly-change chart, oldest first, and a blocking defect for any month in the range with no point.

    The last bar is the month of the newest point (the month so far); the ``bars - 1`` months before it each need their own
    points and the month before the first bar needs points too, for the first change.  Nothing is filled in or carried over."""
    spec = series.spec
    line = series.lines[0] if series.lines else None
    if line is None or not line.points:
        return (), ()
    months: dict[date, list[Decimal]] = {}
    for p in line.points:
        months.setdefault(p.day.replace(day=1), []).append(p.value)
    newest = line.points[-1].day.replace(day=1)
    wanted = [_month_back(newest, n) for n in range(spec.bars, -1, -1)]     # the month before the first bar, then each bar's
    missing = [m for m in wanted if m not in months]
    if missing:
        names = ", ".join(f"{MONTHS[m.month - 1]} {m.year}" for m in missing)
        return (), (Defect(SERIES_DEFECT, f"{line.subject}: no point in {names}, so the monthly change cannot be worked out.",
                           tuple(m.isoformat() for m in missing), True),)
    mean = {m: sum(months[m]) / len(months[m]) for m in wanted}
    bars = tuple(MonthBar(m, mean[m], mean[prev], len(months[m]), m == newest) for prev, m in zip(wanted, wanted[1:]))
    return bars, ()


@dataclass(frozen=True)
class YearBar:
    """One year of a yearly-bars chart: for each tenor the average of the year's monthly averages.

    A month's average is over the auctions whose value date falls in it, and a year's figure is the plain average of its months'
    averages (checked against the published chart of Cytonn Weekly #46.2026: 2025's 91-day and 182-day bars match to the printed
    decimal; the other differences, up to 1.4 points, are put down by Ryan, 2 Dec 2026, to errors in the team's older data).  The last year is the year so far, through the month of the newest point."""

    year: int
    to_date: bool
    averages: tuple[tuple[str, Decimal, int], ...]     # (tenor, the figure in percentage points, months averaged)

    @property
    def label(self) -> str:
        return f"{self.year} YTD" if self.to_date else str(self.year)


def yearly_averages(series: StoreSeries) -> tuple[tuple[YearBar, ...], tuple[Defect, ...]]:
    """The groups of a yearly-bars chart, oldest year first, and the defects found: a tenor with no points in a year blocks the chart,
    a month with no point inside a year blocks it too (a year's average over some of its months is not that year's), never filled in."""
    lines = [line for line in series.lines if line.points]
    if len(lines) != len(series.lines) or not lines:
        return (), ()
    newest = max(line.points[-1].day for line in lines)
    years = list(range(window_start(series.spec, series.week_ending).year, newest.year + 1))
    defects: list[Defect] = []
    by_year: dict[int, list[tuple[str, Decimal, int]]] = {y: [] for y in years}
    for line in lines:
        months: dict[date, list[Decimal]] = {}
        for p in line.points:
            months.setdefault(p.day.replace(day=1), []).append(p.value)
        for y in years:
            last = newest.month if y == newest.year else 12
            have = [m for m in months if m.year == y]
            if not have:
                defects.append(Defect(SERIES_DEFECT, f"{line.subject}: no point in {y}, so that year's bar cannot be drawn.", (str(y),), True))
                continue
            gone = [date(y, m, 1) for m in range(1, last + 1) if date(y, m, 1) not in months]
            if gone:   # a year's figure over some of its months is not that year's figure: the chart is not drawn
                names = ", ".join(f"{MONTHS[m.month - 1]} {m.year}" for m in gone)
                defects.append(Defect(SERIES_DEFECT, f"{line.subject}: no point in {names}, so the {y} bar cannot be worked out.",
                                      tuple(m.isoformat() for m in gone), True))
            by_year[y].append((line.subject, sum(sum(v) / len(v) for v in (months[m] for m in have)) / len(have), len(have)))
    if any(d.blocking for d in defects):
        return (), tuple(defects)
    return tuple(YearBar(y, y == newest.year, tuple(by_year[y])) for y in years), tuple(defects)


@dataclass(frozen=True)
class StorePoint:
    day: date
    value: Decimal      # in percentage points
    source: str         # where the point came from (the results file's address)


@dataclass(frozen=True)
class StoreLine:
    subject: str
    points: tuple[StorePoint, ...]      # oldest first

    @property
    def latest(self) -> Optional[StorePoint]:
        return self.points[-1] if self.points else None


@dataclass(frozen=True)
class StoreSeries:
    spec: StoreSpec
    week_ending: date
    lines: tuple[StoreLine, ...]
    defects: tuple[Defect, ...]

    @property
    def drawn(self) -> bool:
        return not any(d.blocking for d in self.defects)


def window_start(spec: StoreSpec, week_ending: date) -> date:
    """The first of the week-ending date's month, the spec's years (and extra months) earlier: the same for every week of a month.
    A yearly-bars chart starts on the 1st of January that many years back (2023 for a 2026 report)."""
    if spec.chart == "yearly_bars":
        return date(week_ending.year - spec.window_years, 1, 1)
    return _month_back(week_ending.replace(year=week_ending.year - spec.window_years, day=1), spec.extra_months)


def _dates(days: list[date]) -> str:
    shown = ", ".join(d.isoformat() for d in days[:LISTED])
    return shown + (f" and {len(days) - LISTED} more" if len(days) > LISTED else "")


CLOSED_WEEK_SLACK_DAYS = 7      # a closed week may end on the newest point of the week before


def read_store_series(db_path: Optional[Union[Path, str]], spec: StoreSpec, week_ending: date, closed: bool = False) -> StoreSeries:
    """The chart's lines for the report week ending ``week_ending``, with every defect found.

    ``closed``: the week has market holidays (``Week.closed_days``).  A newest point up to ``CLOSED_WEEK_SLACK_DAYS`` older than the
    chart asks for is then not a stop: the chart is drawn to the latest point held and the freshness item says the market was closed,
    for the analyst to accept.  Older than that is still a stale chart that is not drawn."""
    start, last_allowed = window_start(spec, week_ending), week_ending + timedelta(days=spec.ceiling_days)
    this_week = week_ending + timedelta(days=spec.newest_days)   # T-bills: this week's auctions settle from the Saturday after the Friday
    lines: list[StoreLine] = []
    defects: list[Defect] = []
    for key, stored, subject in spec.sources or tuple((spec.key, s, s) for s in spec.subjects):
        rows = store.current(db_path, key, stored, since=start.isoformat(), through=last_allowed.isoformat())
        points = tuple(StorePoint(date.fromisoformat(r["as_of"]), Decimal(r["value"]), r["source_ref"]) for r in rows)
        lines.append(StoreLine(subject, points))
        if not points:
            defects.append(Defect(SERIES_DEFECT, f"{subject}: the history store holds no confirmed points from {start.isoformat()} "
                                  f"to {last_allowed.isoformat()}.", (), True))
            continue
        if len(points) < spec.min_points:
            defects.append(Defect(SERIES_DEFECT, f"{subject}: {len(points)} points are too few for a chart (at least {spec.min_points}).", (), True))
        if closed and this_week - timedelta(days=CLOSED_WEEK_SLACK_DAYS) <= points[-1].day < this_week:
            defects.append(Defect(STALE, f"{subject}: the market was closed for part of the week ending {week_ending.isoformat()}, so the newest "
                                  f"point is dated {points[-1].day.isoformat()}, not {this_week.isoformat()} or later; the chart ends there. "
                                  "Check that no data for the week is missing.", (points[-1].day.isoformat(),), False))
        elif points[-1].day < this_week:
            defects.append(Defect(STALE, f"{subject}: the newest point is dated {points[-1].day.isoformat()}; for the week ending "
                                  f"{week_ending.isoformat()} it should be dated {this_week.isoformat()} or later. "
                                  "The history store is not updated for this week.", (points[-1].day.isoformat(),), True))
        gaps = [b.day for a, b in zip(points, points[1:]) if (b.day - a.day).days > spec.max_gap_days]
        if gaps:
            defects.append(Defect(SERIES_DEFECT, f"{subject}: {len(gaps)} gap(s) of more than {spec.max_gap_days} days before "
                                  f"{_dates(gaps)}; the line is drawn straight across.", tuple(d.isoformat() for d in gaps)))
    known = [{p.day for p in line.points} for line in lines if line.points]
    if len(known) > 1 and len({frozenset(k) for k in known}) > 1:
        odd = sorted(set.union(*known) - set.intersection(*known))
        defects.append(Defect(SERIES_DEFECT, f"The lines do not share their dates: {_dates(odd)} is missing from at least one.",
                              tuple(d.isoformat() for d in odd)))
    return StoreSeries(spec, week_ending, tuple(lines), tuple(defects))
