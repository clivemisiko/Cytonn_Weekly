from __future__ import annotations

from datetime import datetime, timezone

import pytest

from api import notify
from cytonn_weekly import db as database, run_cost
from cytonn_weekly.run_store import RunStore


def _run(store: RunStore, run_id: str, period: str = "Week ending 2026-12-04", section: str = "equities") -> None:
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    store.put_run({
        "run_id": run_id, "report_type": "weekly", "period": period, "section": section, "section_title": "Equities",
        "report_title": "Weekly", "status": "finished", "started_at": now, "finished_at": now, "error": None,
        "review_id": None, "is_dev_draft": 0, "dev_mode_label": None,
    })


def _usage(store: RunStore, run_id: str, tokens_in: int, tokens_out: int = 0) -> None:
    store.put_usage(run_id, {"model": "m", "calls": 1, "input_tokens": tokens_in, "output_tokens": tokens_out})


@pytest.fixture
def store(tmp_path):
    return RunStore(tmp_path / "app.db")


@pytest.fixture
def priced(monkeypatch):
    monkeypatch.setenv(run_cost.INPUT_PRICE_ENV, "3")
    monkeypatch.setenv(run_cost.OUTPUT_PRICE_ENV, "15")
    monkeypatch.setenv(run_cost.BASELINE_RUNS_ENV, "3")


def test_nothing_is_priced_until_both_prices_are_set(store, monkeypatch):
    _run(store, "a")
    _usage(store, "a", 1_000_000, 1_000_000)
    assert run_cost.cost_usd(1, 1) is None
    assert run_cost.list_costs(store.db_path)[0]["cost_usd"] is None
    summary = run_cost.summary(store.db_path)
    assert summary["priced"] is False
    assert summary["all"]["cost_usd"] is None
    assert summary["all"]["input_tokens"] == 1_000_000

    monkeypatch.setenv(run_cost.INPUT_PRICE_ENV, "3")
    assert run_cost.prices() is None


def test_cost_is_tokens_times_the_set_prices(priced):
    assert run_cost.cost_usd(1_000_000, 1_000_000) == 18.0
    assert run_cost.cost_usd(500_000, 0) == 1.5


def test_a_bad_price_is_ignored(monkeypatch):
    monkeypatch.setenv(run_cost.INPUT_PRICE_ENV, "cheap")
    monkeypatch.setenv(run_cost.OUTPUT_PRICE_ENV, "15")
    assert run_cost.prices() is None


def test_summary_totals_per_week_and_month(store, priced):
    _run(store, "a", "Week ending 2026-12-04")
    _usage(store, "a", 1_000_000)
    _run(store, "b", "Week ending 2026-12-11")
    _usage(store, "b", 2_000_000)
    month = datetime.now(timezone.utc).strftime("%Y-%m")
    summary = run_cost.summary(store.db_path, month)
    assert summary["all"]["runs"] == 2
    assert summary["all"]["cost_usd"] == 9.0
    assert summary["all"]["average_cost_usd"] == 4.5
    assert summary["periods"]["Week ending 2026-12-04"]["cost_usd"] == 3.0
    assert summary["periods"]["Week ending 2026-12-11"]["cost_usd"] == 6.0
    assert summary["month"]["runs"] == 2
    assert run_cost.summary(store.db_path, "1999-01")["month"]["runs"] == 0


def test_alert_needs_the_baseline_and_a_cost_over_the_multiple(store, priced):
    for i in range(3):
        _run(store, f"base{i}")
        _usage(store, f"base{i}", 1_000_000)   # 3.0 each, average 3.0, limit 6.0
        assert run_cost.alert_for(store.db_path, f"base{i}") is None

    _run(store, "fine")
    _usage(store, "fine", 2_000_000)           # 6.0, not over the limit
    assert run_cost.alert_for(store.db_path, "fine") is None

    _run(store, "big")
    _usage(store, "big", 2_000_001)
    alert = run_cost.alert_for(store.db_path, "big")
    assert alert is not None
    assert alert["baseline_average_usd"] == 3.0
    assert alert["limit_usd"] == 6.0
    assert alert["baseline_runs"] == 3


def test_no_alert_without_prices(store, monkeypatch):
    for i in range(7):
        _run(store, f"r{i}")
        _usage(store, f"r{i}", 1_000_000 * (i + 1))
    assert run_cost.alert_for(store.db_path, "r6") is None


def test_cost_alert_email_goes_to_the_admins_only(tmp_path):
    from api import auth
    from cytonn_weekly.auto_store import list_users_for_notification

    db_path = tmp_path / "app.db"
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    conn = database.open_db(db_path)
    try:
        with conn.transaction():
            for email, name, role in (("admin@cytonn.com", "Ada", "admin"), ("fi@cytonn.com", "Fiona", "analyst")):
                conn.insert(
                    "INSERT INTO users (email, name, role, password_hash, password_set_at, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (email, name, role, auth._hash_password("correct-horse-1"), now, now), "user_id")
    finally:
        conn.close()
    assert len(list_users_for_notification(db_path)) == 2

    sent: list[tuple] = []
    alert = {"cost_usd": 7.5, "multiple": 2.0, "baseline_runs": 3, "baseline_average_usd": 3.0, "limit_usd": 6.0,
             "period": "Week ending 2026-12-04"}
    assert notify.notify_cost_alert(db_path, alert=alert, section_title="Equities",
                                    send_email=lambda to, subject, body: sent.append((to, subject, body)) or True)
    to, subject, body = sent[0]
    assert to == ["admin@cytonn.com"]
    assert "Run cost alert: Equities" in subject
    assert "USD 7.5000" in body and "USD 6.0000" in body
