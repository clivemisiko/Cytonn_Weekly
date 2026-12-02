"""Check the subscription chart's rule against the published chart (a one-off, read only).

The published chart (Cytonn Weekly #46.2026) shows, for 2023, 2024, 2025 and 2026 YTD, one bar a tenor.  Each year's figure is
here taken as the plain average of the weekly subscription rates the store holds, and printed beside the published bar.
The store holds the weeks from Nov 2024 only, so 2025 and 2026 YTD can be compared.

    python scripts/check_tbill_subscription.py [--db FILE] [--through 2026-11-20]
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from cytonn_weekly.env import load_env
from cytonn_weekly.history import store, tbills

PUBLISHED = {"2025": {"91-day": 201.0, "182-day": 70.6, "364-day": 173.7},
             "2026": {"91-day": 311.3, "182-day": 95.9, "364-day": 147.1}}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=None)
    ap.add_argument("--through", default="2026-11-20")
    args = ap.parse_args()
    load_env()
    for tenor in ("91-day", "182-day", "364-day"):
        rows = store.current(args.db, tbills.SUBSCRIPTION, tenor, since="2025-01-01")
        if not rows:
            print(f"{tenor}: no points in the store")
            continue
        years: dict[str, list[Decimal]] = defaultdict(list)
        for r in rows:
            if r["as_of"] <= args.through:
                years[r["as_of"][:4]].append(Decimal(r["value"]))
        for y, vals in sorted(years.items()):
            pub = PUBLISHED.get(y, {}).get(tenor)
            print(f"{tenor:8} {y}  n={len(vals):3}  mean {sum(vals) / len(vals):8.1f}   published {pub if pub is not None else '-'}")
        # the team's workbook keeps a monthly rate ("Tbills Subcription rates"), so a year may be the average of its months' averages
        # a month's auctions grouped by value date (as the store keeps them) and by auction date (the Thursday before)
        for how, day_of in (("value date", lambda d: d), ("auction date", lambda d: d - timedelta(days=(d.weekday() - 3) % 7 or 7))):
            months: dict[str, list[Decimal]] = defaultdict(list)
            for r in rows:
                months[f"{day_of(date.fromisoformat(r['as_of'])):%Y-%m}"].append(Decimal(r["value"]))
            for y in ("2025", "2026"):
                for last in (("2025-12",) if y == "2025" else ("2026-10", "2026-11")):
                    ms = [sum(v) / len(v) for m, v in sorted(months.items()) if m[:4] == y and m <= last]
                    print(f"{tenor:8} {y}  by {how:12} mean of {len(ms):2} monthly means through {last}: {sum(ms) / len(ms):8.1f}")


if __name__ == "__main__":
    main()
