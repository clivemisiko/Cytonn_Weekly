from __future__ import annotations

import argparse
import getpass
import os
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cytonn_weekly.env import load_env
from cytonn_weekly.weekly import inputs as weekly_inputs
from cytonn_weekly.weekly.week import Week, latest_friday

SLOTS = (
    weekly_inputs.EQUITIES_WORKBOOK,
    weekly_inputs.FI_WORKBOOK,
    weekly_inputs.DP_WORKBOOK,
    weekly_inputs.KCB_DAILY,
    weekly_inputs.CBK_BULLETIN,
    weekly_inputs.NSE_YIELD_CURVE,
)


def detect_slot(path: Path, week: Week, data: bytes) -> str:
    candidates = (
        (weekly_inputs.EQUITIES_WORKBOOK, weekly_inputs.FI_WORKBOOK, weekly_inputs.DP_WORKBOOK)
        if data.startswith(weekly_inputs.XLSX_MAGIC)
        else (weekly_inputs.KCB_DAILY, weekly_inputs.CBK_BULLETIN, weekly_inputs.NSE_YIELD_CURVE)
    )
    for slug in candidates:
        try:
            weekly_inputs.identify(weekly_inputs.BY_SLUG[slug], data, week)
            return slug
        except weekly_inputs.InputError:
            continue
    raise SystemExit(f"Could not detect input slot for {path.name}; pass --slot explicitly.")


def main(argv: list[str] | None = None) -> int:
    load_env(quiet=True)
    parser = argparse.ArgumentParser(description="Upload a local workbook or PDF to the Cytonn Weekly API.")
    parser.add_argument("file", type=Path, help="Path to the .xlsx workbook or .pdf report.")
    parser.add_argument("--slot", choices=SLOTS, default=None, help="Input slot (auto-detected from file contents if omitted).")
    parser.add_argument("--week", default=None, help="Friday YYYY-MM-DD (defaults to latest Friday).")
    parser.add_argument("--url", default=os.environ.get("CYTONN_APP_BASE_URL") or "http://127.0.0.1:8000", help="API base URL.")
    parser.add_argument("--email", default=os.environ.get("CYTONN_UPLOAD_EMAIL") or "", help="Login email if auth is enabled.")
    parser.add_argument("--password", default=os.environ.get("CYTONN_UPLOAD_PASSWORD") or "", help="Login password.")
    args = parser.parse_args(argv)

    if not args.file.is_file():
        raise SystemExit(f"File not found: {args.file}")
    data = args.file.read_bytes()
    week = Week.from_iso(args.week) if args.week else Week(latest_friday())
    slot = args.slot or detect_slot(args.file, week, data)

    base = args.url.rstrip("/")
    headers: dict[str, str] = {}
    with httpx.Client(timeout=60) as client:
        if args.email:
            password = args.password or getpass.getpass(f"Password for {args.email}: ")
            login = client.post(f"{base}/api/auth/login", json={"email": args.email, "password": password})
            if login.status_code >= 400:
                raise SystemExit(f"Login failed ({login.status_code}): {login.text}")
            headers["Authorization"] = f"Bearer {login.json()['token']}"

        res = client.put(
            f"{base}/api/inputs/weekly/{week.ending.isoformat()}/{slot}",
            params={"filename": args.file.name},
            content=data,
            headers=headers,
        )
        if res.status_code >= 400:
            raise SystemExit(f"Upload refused ({res.status_code}): {res.text}")
    print(f"Uploaded {args.file.name} to {slot} for week ending {week.ending.isoformat()}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
