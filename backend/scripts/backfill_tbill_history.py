"""Read CBK's T-bill results PDFs into the history store (average yield and subscription, by tenor).

Dry run unless --apply: it reads and counts, writes nothing, and prints no value.  The PDFs are kept in
<data dir>/tbill_history_results (read through the same hash-checked cache the borrowing log uses), so a re-run
downloads only what is new.  A point the store already holds is never replaced.
"""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

from cytonn_weekly import db
from cytonn_weekly.env import load_env
from cytonn_weekly.fixed_income.net_borrowing import ResultsCache
from cytonn_weekly.history import tbills
from cytonn_weekly.paths import DATA_DIR


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="Read CBK's T-bill results into the history store. Dry run unless --apply.")
    ap.add_argument("--from", dest="start", type=date.fromisoformat, default=date(2024, 9, 1), help="first value date (default 2024-09-01)")
    ap.add_argument("--to", dest="end", type=date.fromisoformat, default=date.today(), help="last value date (default today)")
    ap.add_argument("--db", type=Path, help="a SQLite file (a scratch database); without it, the configured database")
    ap.add_argument("--apply", action="store_true", help="add the points the store does not hold yet")
    args = ap.parse_args(argv)
    load_env()
    kind, path = db.target(args.db)
    print(f"database: {kind}" + (f" ({path})" if path else "") + f"; {'APPLY' if args.apply else 'dry run, nothing is written'}")
    cache = ResultsCache(DATA_DIR / "tbill_history_results")
    report = tbills.backfill(args.db, args.start, args.end, get=cache.get, apply=args.apply)
    print(f"results files in range: {report['auctions']}, readable: {report['readable']}; first {report['first']}, last {report['last']}")
    for key, n in report["points"].items():
        print(f"  {key}: {n} points ready")
    for line in report["left_out"][:20]:
        print(f"  left out: {line}")
    if len(report["left_out"]) > 20:
        print(f"  ... and {len(report['left_out']) - 20} more left out")
    if report["written"] is not None:
        print(f"  written: {report['written']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
