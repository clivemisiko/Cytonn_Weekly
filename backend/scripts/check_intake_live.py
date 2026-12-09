from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from api import inbox_ingest
from cytonn_weekly.env import load_env
from cytonn_weekly.weekly.week import Week, latest_friday


def main() -> int:
    parser = argparse.ArgumentParser(description="Poll the intake mailbox once for one week and print what was filed. No drafting, no model calls.")
    parser.add_argument("--week", help="the Friday the week ends on, YYYY-MM-DD (default: the latest Friday)")
    args = parser.parse_args()
    load_env(quiet=True)
    if not inbox_ingest.ingest_configured():
        print("Intake is not configured: set CYTONN_INGEST_EMAIL and CYTONN_INGEST_PASSWORD in .env.")
        return 1
    friday = date.fromisoformat(args.week) if args.week else latest_friday(date.today())
    week = Week(friday)
    print(f"Polling for the week ending {week.ending.isoformat()} (mail since {week.monday.isoformat()}); replies are "
          f"{'ON' if inbox_ingest.reply_enabled() else 'off'}")
    result = inbox_ingest.ingest_week(week)
    print(f"Messages checked: {result['checked_messages']}")
    for item in result["stored"]:
        extra = f" ({item['sector']})" if item.get("sector") else ""
        print(f"  filed: {item['slot']}{extra} -> {item['stored_name']}")
    for name in result.get("unplaced", []):
        print(f"  not filed, no sector named: {name}")
    if not result["stored"] and not result.get("unplaced"):
        print("  nothing new")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
