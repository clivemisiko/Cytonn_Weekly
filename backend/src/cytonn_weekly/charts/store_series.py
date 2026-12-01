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


TBILL_YIELDS = StoreSpec(
    id="tbill_yields",
    title="T-bill yields chart",
    caption="The chart below shows the performance of the 91-day, 182-day and 364-day papers over the last two years",
    key="fi.tbill.yield", subjects=("91-day", "182-day", "364-day"), unit="pct", window_years=2,
    name="T-Bill Yields(%)",
)
STORE_SPECS = {s.id: s for s in (TBILL_YIELDS,)}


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
    """The first of the week-ending date's month, the spec's years earlier: the same for every week of a month."""
    return week_ending.replace(year=week_ending.year - spec.window_years, day=1)


def _dates(days: list[date]) -> str:
    shown = ", ".join(d.isoformat() for d in days[:LISTED])
    return shown + (f" and {len(days) - LISTED} more" if len(days) > LISTED else "")


def read_store_series(db_path: Optional[Union[Path, str]], spec: StoreSpec, week_ending: date) -> StoreSeries:
    """The chart's lines for the report week ending ``week_ending``, with every defect found."""
    start, last_allowed = window_start(spec, week_ending), week_ending + timedelta(days=7)
    this_week = week_ending + timedelta(days=1)   # this week's auctions settle from the Saturday after the Friday
    lines: list[StoreLine] = []
    defects: list[Defect] = []
    for subject in spec.subjects:
        rows = store.current(db_path, spec.key, subject, since=start.isoformat(), through=last_allowed.isoformat())
        points = tuple(StorePoint(date.fromisoformat(r["as_of"]), Decimal(r["value"]), r["source_ref"]) for r in rows)
        lines.append(StoreLine(subject, points))
        if not points:
            defects.append(Defect(SERIES_DEFECT, f"{subject}: the history store holds no confirmed points from {start.isoformat()} "
                                  f"to {last_allowed.isoformat()}.", (), True))
            continue
        if len(points) < spec.min_points:
            defects.append(Defect(SERIES_DEFECT, f"{subject}: {len(points)} points are too few for a chart (at least {spec.min_points}).", (), True))
        if points[-1].day < this_week:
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
