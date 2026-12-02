"""The two NASI charts read from the history store, not from a workbook.  No drawing, no review items.

The history store already keeps the market P/E (``eq.pe``) and dividend yield (``eq.dividend_yield``): the importer
reads the analysts' workbook once, and every weekly form save adds that week's typed figure (history/weekly.py).  This
reader turns those confirmed points into the same ``ChartSeries`` the workbook reader makes, so the average, the
window, the drawing, the checks against the draft and the review items all work on it unchanged.

It is used when no workbook is uploaded for the week, or when the uploaded one cannot give the chart (not updated
for this week, say) and the store can.  It never repairs or invents a point:

* Only confirmed points are read (a figure waiting for confirmation is not a chart's).
* No point dated after the report's date is read, so a replay of an earlier week is the chart it was then.
* Blocking (the chart is not drawn): too few points, or a newest point older than the report's date.
* The store holds the dividend yield in percentage points, as the chart works in them.
"""

from __future__ import annotations

import logging
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Optional, Union

from cytonn_weekly.charts.series import ChartSeries, Defect, Point
from cytonn_weekly.charts.specs import ChartSpec
from cytonn_weekly.history import store

log = logging.getLogger(__name__)

KEYS = {"nasi_pe": "eq.pe", "nasi_yield": "eq.dividend_yield"}
ORIGIN = "history"
SOURCE_NAME = "the history store"


def read_nasi_store(db_path: Optional[Union[Path, str]], spec: ChartSpec, week_ending: date) -> ChartSeries:
    """The chart's series for the report dated ``week_ending``, from the store's confirmed points, with every defect."""
    key = KEYS[spec.id]

    def stop(kind: str, message: str) -> ChartSeries:
        return ChartSeries(spec, week_ending, "", (), (Defect(kind, message, (), True),), None)

    try:
        rows = store.current(db_path, key, "", through=week_ending.isoformat())
        points = tuple(Point(date.fromisoformat(r["as_of"]), Decimal(r["value"]), i, r["as_of"]) for i, r in enumerate(rows, 1))
    except (InvalidOperation, ValueError, store.HistoryError):
        return stop("store_unreadable", f"The history store's {key} points could not be read.")
    except Exception as exc:  # noqa: BLE001 - a store that cannot be read never fails a draft
        log.warning("history store: %s could not be read for a chart (%s)", key, type(exc).__name__)
        return stop("store_unreadable", f"The history store could not be read ({type(exc).__name__}).")
    if not points:
        return stop("empty", f"The history store holds no confirmed {key} points up to {week_ending.isoformat()}.")
    defects = []
    if len(points) < spec.min_points:
        defects.append(Defect("too_few", f"Only {len(points)} stored points; a chart needs at least {spec.min_points}.", (), True))
    newest = points[-1]
    if newest.day < week_ending:
        defects.append(Defect(
            "stale", f"The newest stored point is dated {newest.day.isoformat()}; for the week ending {week_ending.isoformat()} it "
                     f"should be dated {week_ending.isoformat()} or later. This week's figure is not on the weekly form yet.",
            (newest.cell,), True))
    return ChartSeries(spec, week_ending, "", points, tuple(defects), None)
