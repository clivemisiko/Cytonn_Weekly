"""Read CBK's weekly bulletins into the history store (the daily interbank rate).

Dry run unless --apply: it reads and counts, writes nothing, and prints no value.  The PDFs are kept in
<data dir>/reserves_history_bulletins (read through the same hash-checked cache the T-bill backfill uses).  A point the store
already holds is never replaced.  It says how far back CBK's listing page goes, so a start date it cannot reach is not a surprise.
"""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

from cytonn_weekly import db
from cytonn_weekly.env import load_env
from cytonn_weekly.fixed_income.net_borrowing import ResultsCache
from cytonn_weekly.history import interbank
from cytonn_weekly.paths import DATA_DIR


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="Read CBK's weekly bulletins into the history store. Dry run unless --apply.")
    ap.add_argument("--from", dest="start", type=date.fromisoformat, default=date(2022, 11, 1), help="first issue date (default 2022-11-01)")
    ap.add_argument("--to", dest="end", type=date.fromisoformat, default=date.today(), help="last issue date (default today)")
    ap.add_argument("--db", type=Path, help="a SQLite file (a scratch database); without it, the configured database")
    ap.add_argument("--apply", action="store_true", help="add the points the store does not hold yet")
    args = ap.parse_args(argv)
    load_env()
    kind, path = db.target(args.db)
    print(f"database: {kind}" + (f" ({path})" if path else "") + f"; {'APPLY' if args.apply else 'dry run, nothing is written'}")
    cache = ResultsCache(DATA_DIR / "reserves_history_bulletins")
    report = interbank.backfill(args.db, args.start, args.end, get=cache.get, apply=args.apply)
    print(f"CBK's listing links {report['links']} bulletins ({report['undated']} with no readable date), issued {report['listing_first']} "
          f"to {report['listing_last']}")
    print(f"bulletins in range: {report['bulletins']}, with Table 3 read: {report['readable']}; days {report['first']} to {report['last']}")
    print(f"  fi.interbank.rate: {report['points']} points ready; rate column headed as: {report['bases']}")
    for line in report["left_out"][:20]:
        print(f"  left out: {line}")
    if len(report["left_out"]) > 20:
        print(f"  ... and {len(report['left_out']) - 20} more left out")
    print(f"revisions (a later bulletin printing another rate for a day; the later one is used): {len(report['revisions'])}")
    for line in report["revisions"][:10]:
        print(f"  {line}")
    if report["written"] is not None:
        print(f"  written: {report['written']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
