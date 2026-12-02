"""Check the 91-day yield growth rule against the published chart (a one-off, read only).

Each bar is taken to be the month's average 91-day yield less the previous month's, in basis points.  A month's auctions are
grouped two ways, by value date (as the store keeps them) and by auction date (taken as the Thursday before the value date),
and both are printed beside the bars of the published chart (Cytonn Weekly, issue id 901) so the rule can be read off.

    python scripts/check_tbill_growth.py [--db FILE]
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from cytonn_weekly.env import load_env
from cytonn_weekly.history import store, tbills

PUBLISHED = {"2025-11": -8.4, "2025-12": -2.4, "2026-01": -4.7, "2026-02": -10.6, "2026-03": -7.2, "2026-04": -4.3,
             "2026-05": 73.2, "2026-06": 42.7, "2026-07": 15.0, "2026-08": -3.1, "2026-09": -0.4, "2026-10": -1.7,
             "2026-11": -1.0}


def auction_day(value_day: date) -> date:
    back = (value_day.weekday() - 3) % 7 or 7     # the Thursday before
    return value_day - timedelta(days=back)


def growth(points: list[tuple[date, Decimal]]) -> dict[str, tuple[Decimal, int, Decimal]]:
    months: dict[str, list[Decimal]] = defaultdict(list)
    for day, value in points:
        months[f"{day:%Y-%m}"].append(value)
    keys = sorted(months)
    avg = {k: sum(months[k]) / len(months[k]) for k in keys}
    return {k: (avg[k], len(months[k]), (avg[k] - avg[p]) * 100) for p, k in zip(keys, keys[1:])}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=None)
    args = ap.parse_args()
    load_env()      # CYTONN_DATABASE_URL from .env, as the backfill reads it
    rows = store.current(args.db, tbills.YIELD, "91-day", since="2025-09-01")
    pts = [(date.fromisoformat(r["as_of"]), Decimal(r["value"])) for r in rows]
    if not pts:
        raise SystemExit("the store holds no confirmed 91-day yields from 2025-09-01; is this the database the backfill wrote to?")
    by_value = growth(pts)
    by_auction = growth([(auction_day(d), v) for d, v in pts])
    print(f"{len(pts)} points, {pts[0][0]} to {pts[-1][0]}")
    print(f"{'month':8} {'published':>9} | {'by value date':>22} | {'by auction date':>22}")
    for m, pub in PUBLISHED.items():
        cells = []
        for g in (by_value, by_auction):
            a, n, bps = g.get(m, (None, 0, None))
            cells.append("missing".rjust(22) if bps is None else f"{bps:7.1f} bps  avg {a:.3f} n={n}")
        print(f"{m:8} {pub:9.1f} | {cells[0]:>22} | {cells[1]:>22}")


if __name__ == "__main__":
    main()
