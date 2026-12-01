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
from cytonn_weekly.charts import draw_lines, store_series
from cytonn_weekly.env import load_env
from cytonn_weekly.history import store, tbills
from cytonn_weekly.paths import DATA_DIR


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="Render the T-bill yields chart from the history store.")
    ap.add_argument("--db", type=Path, help="a SQLite file (a scratch database); without it, the configured database")
    ap.add_argument("--week", type=date.fromisoformat, help="the report Friday (default: the week of the newest point)")
    ap.add_argument("--out", type=Path, help="the PNG to write")
    args = ap.parse_args(argv)
    load_env()
    kind, path = db.target(args.db)
    print(f"database: {kind}" + (f" ({path})" if path else ""))
    spec = store_series.TBILL_YIELDS
    week = args.week
    if week is None:
        newest = store.current(args.db, spec.key, spec.subjects[0])
        if not newest:
            print("the store holds no confirmed T-bill yield points")
            return 1
        week = tbills.week_ending_of(date.fromisoformat(newest[-1]["as_of"]))
    series = store_series.read_store_series(args.db, spec, week)
    print(f"week ending {week.isoformat()}; window from {store_series.window_start(spec, week).isoformat()}")
    for line in series.lines:
        print(f"  {line.subject}: {len(line.points)} points" + (f", newest {line.latest.day.isoformat()}" if line.latest else ""))
    for d in series.defects:
        print(f"  {'BLOCKING' if d.blocking else 'note'}: {d.message}")
    if not series.drawn:
        print("not drawn")
        return 1
    out = args.out or DATA_DIR / "chart_previews" / f"tbill_yields_{week.isoformat()}.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(draw_lines.render_png(series))
    print(f"wrote {out}")
    print(draw_lines.alt_text(series))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
