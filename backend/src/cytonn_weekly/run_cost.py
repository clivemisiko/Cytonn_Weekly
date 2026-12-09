from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path
from typing import Any, Optional, Union

from cytonn_weekly import db

INPUT_PRICE_ENV = "CYTONN_COST_INPUT_USD_PER_MTOK"
OUTPUT_PRICE_ENV = "CYTONN_COST_OUTPUT_USD_PER_MTOK"
BASELINE_RUNS_ENV = "CYTONN_COST_BASELINE_RUNS"
ALERT_MULTIPLE_ENV = "CYTONN_COST_ALERT_MULTIPLE"

DEFAULT_BASELINE_RUNS = 5
DEFAULT_ALERT_MULTIPLE = 2.0


def _float_env(name: str, low: float, high: float) -> Optional[float]:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return None
    try:
        value = float(raw)
    except ValueError:
        return None
    return value if low <= value <= high else None


def prices() -> Optional[tuple[float, float]]:
    """(input, output) USD per million tokens, or None until both are set: no price is ever assumed."""
    inp = _float_env(INPUT_PRICE_ENV, 0.0, 10_000.0)
    out = _float_env(OUTPUT_PRICE_ENV, 0.0, 10_000.0)
    if inp is None or out is None:
        return None
    return inp, out


def baseline_runs() -> int:
    value = _float_env(BASELINE_RUNS_ENV, 1, 50)
    return int(value) if value is not None else DEFAULT_BASELINE_RUNS


def alert_multiple() -> float:
    value = _float_env(ALERT_MULTIPLE_ENV, 1.0, 100.0)
    return value if value is not None else DEFAULT_ALERT_MULTIPLE


def cost_usd(input_tokens: int, output_tokens: int) -> Optional[float]:
    rates = prices()
    if rates is None:
        return None
    return (input_tokens * rates[0] + output_tokens * rates[1]) / 1_000_000


def list_costs(db_path: Optional[Union[Path, str]] = None) -> list[dict[str, Any]]:
    """Every saved draft usage, oldest first, with the run's week, section and start, and its cost when prices are set."""
    conn = db.open_db(db_path)
    try:
        rows = conn.execute(
            "SELECT u.run_id, u.model, u.calls, u.input_tokens, u.output_tokens, u.calls_without_token_counts, u.saved_at, "
            "r.period, r.section, r.started_at "
            "FROM draft_usage u LEFT JOIN draft_runs r ON r.run_id = u.run_id ORDER BY u.saved_at, u.run_id"
        ).fetchall()
    finally:
        conn.close()
    out = []
    for r in rows:
        row = dict(r)
        row["cost_usd"] = cost_usd(row["input_tokens"], row["output_tokens"])
        out.append(row)
    return out


def summary(db_path: Optional[Union[Path, str]] = None, month: Optional[str] = None) -> dict[str, Any]:
    """Run counts, tokens and cost in total, per period (week) and for one month (``YYYY-MM``, by the run's save time)."""
    rows = list_costs(db_path)
    priced = prices() is not None
    month = month or datetime.now().strftime("%Y-%m")

    def total(items: list[dict[str, Any]]) -> dict[str, Any]:
        costs = [i["cost_usd"] for i in items if i["cost_usd"] is not None]
        return {
            "runs": len(items),
            "input_tokens": sum(i["input_tokens"] for i in items),
            "output_tokens": sum(i["output_tokens"] for i in items),
            "cost_usd": round(sum(costs), 4) if priced else None,
            "average_cost_usd": round(sum(costs) / len(costs), 4) if priced and costs else None,
        }

    by_period: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        by_period.setdefault(row["period"] or "", []).append(row)
    return {
        "priced": priced,
        "baseline_runs": baseline_runs(),
        "alert_multiple": alert_multiple(),
        "all": total(rows),
        "month": {"month": month, **total([r for r in rows if r["saved_at"].startswith(month)])},
        "periods": {period: total(items) for period, items in sorted(by_period.items())},
        "calls_without_token_counts": sum(r["calls_without_token_counts"] for r in rows),
    }


def alert_for(db_path: Optional[Union[Path, str]], run_id: str) -> Optional[dict[str, Any]]:
    """The run's cost against the average of the first runs, when it is over that average times the multiple.

    The first ``baseline_runs()`` priced runs are the baseline and never raise the alert themselves.
    """
    if prices() is None:
        return None
    priced = [r for r in list_costs(db_path) if r["cost_usd"] is not None]
    index = next((i for i, r in enumerate(priced) if r["run_id"] == run_id), None)
    n = baseline_runs()
    if index is None or index < n:
        return None
    baseline = [r["cost_usd"] for r in priced[:n]]
    average = sum(baseline) / n
    cost = priced[index]["cost_usd"]
    limit = average * alert_multiple()
    if average <= 0 or cost <= limit:
        return None
    return {"run_id": run_id, "cost_usd": cost, "baseline_average_usd": average, "limit_usd": limit,
            "baseline_runs": n, "multiple": alert_multiple(), "period": priced[index]["period"], "section": priced[index]["section"]}
