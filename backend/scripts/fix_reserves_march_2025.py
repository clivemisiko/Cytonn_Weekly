"""Correct two months-of-import-cover points the "latest bulletin wins" rule got wrong (a one-off).

CBK first printed 5.1 months for the Thursdays 13 Mar to 3 Apr 2025, corrected them to 4.5 and 4.4 in the bulletin of 11 April 2025 (the
weeks before and after sit at 4.4 to 4.7), and the bulletin of 25 April repeated the stale 5.1 for 27 Mar and 3 Apr.  The store took the
25 April figures.  This records the 11 April figures for those two days as new versions of the points (the old ones stay in the history).
Dry run unless --apply.

    python scripts/fix_reserves_march_2025.py [--apply]
"""

from __future__ import annotations

import argparse
from datetime import date
from decimal import Decimal

from cytonn_weekly import db
from cytonn_weekly.env import load_env
from cytonn_weekly.history import reserves, store

CORRECTIONS = {date(2025, 3, 27): Decimal("4.5"), date(2025, 4, 3): Decimal("4.4")}
FROM_BULLETIN = date(2025, 3, 20)     # its point holds the address of the bulletin of 11 April 2025 (4.5)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()
    load_env()
    kind, _ = db.target(None)
    rows = {r["as_of"]: r for r in store.current(None, reserves.MONTHS, "", since="2025-03-01", through="2025-04-30")}
    print(f"database: {kind}; {'APPLY' if args.apply else 'dry run, nothing is written'}")
    ref = rows[FROM_BULLETIN.isoformat()]["source_ref"]
    if "April%2011%202025" not in ref:
        raise SystemExit(f"the point of {FROM_BULLETIN} does not come from the bulletin of 11 April 2025 ({ref}); not changing anything")
    for day, value in CORRECTIONS.items():
        now = rows[day.isoformat()]["value"]
        print(f"  {day}: {now} -> {value}   (from {ref.rsplit('/', 1)[-1][:50]})")
        if args.apply and Decimal(now) != value:
            store.record(None, **reserves._spec(reserves.MONTHS, day, value, ref))
    if args.apply:
        for r in store.current(None, reserves.MONTHS, "", since="2025-03-01", through="2025-04-30"):
            print("  now", r["as_of"], r["value"])


if __name__ == "__main__":
    main()
