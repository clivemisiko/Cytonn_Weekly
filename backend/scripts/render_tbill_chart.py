"""Render the T-bill yields chart from the history store to a PNG, to look at it (nothing is saved to a review).

Prints the defects the reader found (never a figure) and the file written.  Without --week it uses the report week of the newest
point.  The picture goes to <data dir>/chart_previews unless --out names a file.
"""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

from cytonn_weekly import db
from cytonn_weekly.charts import draw_bars, draw_daily, draw_dual, draw_groups, draw_lines, store_series
from cytonn_weekly.env import load_env
from cytonn_weekly.history import reserves, store, tbills
from cytonn_weekly.paths import DATA_DIR


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="Render the T-bill yields chart from the history store.")
    ap.add_argument("--db", type=Path, help="a SQLite file (a scratch database); without it, the configured database")
    ap.add_argument("--week", type=date.fromisoformat, help="the report Friday (default: the week of the newest point)")
    ap.add_argument("--out", type=Path, help="the PNG to write")
    ap.add_argument("--chart", choices=("yields", "growth", "cover", "subscription", "interbank"), default="yields", help="the three-line yields chart, the 91-day growth bars, the import cover chart or the subscription bars")
    args = ap.parse_args(argv)
    load_env()
    kind, path = db.target(args.db)
    print(f"database: {kind}" + (f" ({path})" if path else ""))
    spec = {"growth": store_series.TBILL_GROWTH, "cover": store_series.IMPORT_COVER,
                                  "subscription": store_series.TBILL_SUBSCRIPTION, "interbank": store_series.INTERBANK}.get(args.chart, store_series.TBILL_YIELDS)
    drawer = {"growth": draw_bars, "cover": draw_dual, "subscription": draw_groups, "interbank": draw_daily}.get(args.chart, draw_lines)
    week = args.week
    if week is None:
        key, stored, _ = (spec.sources or ((spec.key, spec.subjects[0], ""),))[0]
        newest = store.current(args.db, key, stored)
        if not newest:
            print(f"the store holds no confirmed points of {key}")
            return 1
        week_of = reserves.week_ending_of if spec.sources else tbills.week_ending_of   # a Thursday or a day: the Friday on or after it
        week = week_of(date.fromisoformat(newest[-1]["as_of"]))
    series = store_series.read_store_series(args.db, spec, week)
    print(f"week ending {week.isoformat()}; window from {store_series.window_start(spec, week).isoformat()}")
    for line in series.lines:
        print(f"  {line.subject}: {len(line.points)} points" + (f", newest {line.latest.day.isoformat()}" if line.latest else ""))
    for d in series.defects:
        print(f"  {'BLOCKING' if d.blocking else 'note'}: {d.message}")
    if spec.chart == "monthly_change":
        bars, defects = store_series.monthly_changes(series)
        for d in defects:
            print(f"  BLOCKING: {d.message}")
        for b in bars:
            print(f"  {b.label:8} {draw_bars.bps_label(b.bps):>7} bps  (average {b.average:.4f}, {b.count} auctions)")
        if defects:
            print("not drawn")
            return 1
    if spec.chart == "yearly_bars":
        groups, defects = store_series.yearly_averages(series)
        for d in defects:
            print(f"  {'BLOCKING' if d.blocking else 'note'}: {d.message}")
        for g in groups:
            print(f"  {g.label:9} " + "  ".join(f"{s} {draw_groups.label(v)} ({n} months)" for s, v, n in g.averages))
        if any(d.blocking for d in defects):
            print("not drawn")
            return 1
    if not series.drawn:
        print("not drawn")
        return 1
    out = args.out or DATA_DIR / "chart_previews" / f"{spec.id}_{week.isoformat()}.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(drawer.render_png(series))
    print(f"wrote {out}")
    print(drawer.alt_text(series))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
