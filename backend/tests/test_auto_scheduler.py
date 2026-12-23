from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api import auth
from api.main import create_app
from api.scheduler import NAIROBI_TZ
from cytonn_weekly import auto_store, db as database
from cytonn_weekly.digital_payments import review_run as dp_run
from cytonn_weekly.equities import weekly as eq_weekly
from cytonn_weekly.fixed_income import weekly as fi_weekly
from cytonn_weekly.real_estate import review_run as re_run
from cytonn_weekly.report_sections import SECTIONS, latest_runs
from cytonn_weekly.report_types import WEEKLY
from tests.review_helpers import ROWS, TODAY, FakeProvider, LocalFakeProvider, make_review

PW = "correct-horse-1"
REAL_DP = dp_run.build_digital_payments_review
ASSIGNMENT_MAIL = ("Section Assigned", "Action Required: Draft ", "Draft Pending", "Unassigned Sections")


def _seed_users(db_path: Path) -> None:
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    conn = database.open_db(db_path)
    try:
        with conn.transaction():
            for email, name, role in (
                ("admin@cytonn.com", "Ada Admin", "admin"),
                ("fi@cytonn.com", "Fiona Fixed", "analyst"),
                ("eq@cytonn.com", "Eli Equities", "analyst"),
                ("dp@cytonn.com", "Dana Digital", "analyst"),
            ):
                conn.insert(
                    "INSERT INTO users (email, name, role, password_hash, password_set_at, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (email, name, role, auth._hash_password(PW), now, now),
                    "user_id",
                )
    finally:
        conn.close()


def _wait_until_settled(app, period: str, sections: tuple[str, ...], timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        records = auto_store.list_auto_runs(WEEKLY, period, app.state.auto_scheduler._deps.db_path)
        if all(records.get(s, {}).get("status") in ("finished", "failed", "skipped") for s in sections):
            return
        time.sleep(0.02)
    raise AssertionError(f"timed out waiting for {sections}; current={auto_store.list_auto_runs(WEEKLY, period, app.state.auto_scheduler._deps.db_path)}")


def _patch_builders(monkeypatch, *, fail_sections: set[str] | None = None, local_dp: bool = False) -> None:
    fail_sections = fail_sections or set()

    def fake_review(slug: str, on_event=None):
        if slug in fail_sections:
            raise ValueError(f"synthetic failure for {slug}")
        if slug == "digital_payments":
            provider = LocalFakeProvider() if local_dp else FakeProvider()
            return REAL_DP(provider=provider, today=TODAY, fetch_table=lambda today: ROWS, on_event=on_event)
        review = make_review(tamper=False)
        review.section["section"] = slug
        return review

    monkeypatch.setattr(dp_run, "build_digital_payments_review", lambda on_event=None, **_: fake_review("digital_payments", on_event))
    monkeypatch.setattr(fi_weekly, "build_fixed_income_review", lambda on_event=None, **_: fake_review("fixed_income", on_event))
    monkeypatch.setattr(eq_weekly, "build_equities_weekly_review", lambda on_event=None, **_: fake_review("equities", on_event))
    monkeypatch.setattr(re_run, "build_real_estate_review", lambda on_event=None, **_: fake_review("real_estate", on_event))


@pytest.fixture
def env(monkeypatch, tmp_path):
    monkeypatch.setenv("CYTONN_JWT_SECRET", "test-secret-" + "x" * 32)
    monkeypatch.setenv("CYTONN_APP_BASE_URL", "https://weekly.example.test")
    monkeypatch.delenv("CYTONN_REQUIRE_AUTH", raising=False)
    monkeypatch.setattr(auth, "_send_email", lambda *a, **k: None)
    auth._active.clear()

    db_path = tmp_path / "app.db"
    _seed_users(db_path)

    sent: list[tuple[list[str], str, str]] = []

    def capture_email(to_addrs: list[str], subject: str, body: str) -> bool:
        if not any(word in subject for word in ASSIGNMENT_MAIL):   # these tests count draft mail; the assignment mail has its own test
            sent.append((to_addrs, subject, body))
        return True

    def missing_bulletin(_day):
        raise FileNotFoundError("not published yet")

    clock_box = {"t": datetime(2026, 12, 5, 1, 0, tzinfo=NAIROBI_TZ).timestamp()}

    app = create_app(
        db_path=db_path,
        load_dotenv=False,
        clock=lambda: clock_box["t"],
        inputs_root=tmp_path / "inputs" / "weekly",
        charts_root=tmp_path / "charts",
        sources_root=tmp_path / "inputs" / "sources",
        export_root=tmp_path / "exports",
        fetch_bulletin=missing_bulletin,
        fetch_usd_rates=lambda: {},
        fetch_items=lambda *a, **k: ([], ""),
        send_email=capture_email,
    )
    return TestClient(app), app, db_path, sent, clock_box


def _admin_headers(client: TestClient) -> dict[str, str]:
    res = client.post("/api/auth/login", json={"email": "admin@cytonn.com", "password": PW})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['token']}"}


def test_assignments_and_recipient_fallback(env):
    _, _, db_path, _, _ = env
    auto_store.set_assignments({"digital_payments": "dp@cytonn.com"}, db_path)

    assigned = auto_store.section_recipients("digital_payments", db_path)
    assert [u["email"] for u in assigned] == ["dp@cytonn.com"]

    fallback = auto_store.section_recipients("real_estate", db_path)
    assert [u["email"] for u in fallback] == ["fi@cytonn.com", "eq@cytonn.com", "dp@cytonn.com"]

    with pytest.raises(ValueError, match="Unknown user"):
        auto_store.set_assignments({"equities": "nobody@cytonn.com"}, db_path)


def test_only_digital_payments_is_drafted_automatically_and_its_analyst_is_told(env, monkeypatch):
    _, app, db_path, sent, _ = env
    _patch_builders(monkeypatch)
    auto_store.set_assignments({
        "fixed_income": "fi@cytonn.com",
        "equities": "eq@cytonn.com",
        "digital_payments": "dp@cytonn.com",
    }, db_path)

    scheduler = app.state.auto_scheduler
    period = "Week ending 2026-12-04"

    # Thursday afternoon: outside Friday 20:00 -> Saturday 19:30 window -> no-op
    thu = datetime(2026, 12, 3, 15, 0, tzinfo=NAIROBI_TZ)
    assert scheduler.tick(now=thu) == []
    assert sent == []

    # Friday 20:30 EAT: Digital Payments waits for 00:15 Saturday; no other section is ever queued
    fri_night = datetime(2026, 12, 4, 20, 30, tzinfo=NAIROBI_TZ)
    rows = {r["section"]: r for r in scheduler.tick(now=fri_night)}
    assert {slug: r["status"] for slug, r in rows.items()} == {"digital_payments": "pending"}
    assert sent == []

    # Saturday 00:30 EAT: Digital Payments is ready (post-US close) and notifies only dp@cytonn.com
    sat_night = datetime(2026, 12, 5, 0, 30, tzinfo=NAIROBI_TZ)
    scheduler.tick(now=sat_night)
    _wait_until_settled(app, period, ("digital_payments",))
    assert len(sent) == 1
    assert sent[0][0] == ["dp@cytonn.com"]
    assert "Ready for Review: Digital Payments" in sent[0][1]
    assert "https://weekly.example.test/?section=digital_payments" in sent[0][2]

    # Later on Saturday: nothing else is drafted, nothing is approved, and nothing is sent twice
    for hour in (8, 12, 19):
        scheduler.tick(now=datetime(2026, 12, 5, hour, 15, tzinfo=NAIROBI_TZ))
    saved = latest_runs(db_path, WEEKLY, period)
    assert set(saved) == {"digital_payments"} and saved["digital_payments"]["decision"] is None
    assert set(auto_store.list_auto_runs(WEEKLY, period, db_path)) == {"digital_payments"}
    assert len([m for m in sent if "Ready for Review" in m[1]]) == 1


def test_scheduler_marks_dev_mode_and_retries_failed_runs(env, monkeypatch):
    _, app, db_path, sent, clock_box = env
    monkeypatch.setenv("CYTONN_AUTO_MAX_RETRIES", "2")
    monkeypatch.setenv("CYTONN_AUTO_RETRY_MINUTES", "10")
    auto_store.set_assignments({"digital_payments": "dp@cytonn.com"}, db_path)

    _patch_builders(monkeypatch, fail_sections={"digital_payments"}, local_dp=True)
    scheduler = app.state.auto_scheduler
    period = "Week ending 2026-12-04"
    sat = datetime(2026, 12, 5, 1, 0, tzinfo=NAIROBI_TZ)

    # Attempt 1 fails -> schedules retry, does not notify yet
    scheduler.tick(now=sat)
    _wait_until_settled(app, period, ("digital_payments",))
    row = auto_store.list_auto_runs(WEEKLY, period, db_path)["digital_payments"]
    assert row["status"] == "failed"
    assert row["attempts"] == 1
    assert row["next_retry_at"] is not None
    assert sent == []

    # Before retry window elapses -> does not retry yet
    clock_box["t"] = (sat + timedelta(minutes=5)).timestamp()
    scheduler.tick(now=sat + timedelta(minutes=5))
    assert auto_store.list_auto_runs(WEEKLY, period, db_path)["digital_payments"]["attempts"] == 1

    # Attempt 2 succeeds (still local dev provider) -> notifies with [DEV MODE]
    _patch_builders(monkeypatch, fail_sections=set(), local_dp=True)
    clock_box["t"] = (sat + timedelta(minutes=11)).timestamp()
    scheduler.tick(now=sat + timedelta(minutes=11))
    _wait_until_settled(app, period, ("digital_payments",))
    row = auto_store.list_auto_runs(WEEKLY, period, db_path)["digital_payments"]
    assert row["status"] == "finished"
    assert row["attempts"] == 2
    assert len(sent) == 1
    assert sent[0][1].startswith("[DEV MODE] ")
    assert "DEV MODE" in sent[0][2]


def test_scheduler_notifies_on_final_failure(env, monkeypatch):
    _, app, db_path, sent, _ = env
    monkeypatch.setenv("CYTONN_AUTO_MAX_RETRIES", "1")
    auto_store.set_assignments({"digital_payments": "dp@cytonn.com"}, db_path)
    _patch_builders(monkeypatch, fail_sections={"digital_payments"})

    scheduler = app.state.auto_scheduler
    period = "Week ending 2026-12-04"
    scheduler.tick(now=datetime(2026, 12, 5, 9, 0, tzinfo=NAIROBI_TZ))
    _wait_until_settled(app, period, ("digital_payments",))

    row = auto_store.list_auto_runs(WEEKLY, period, db_path)["digital_payments"]
    assert row["status"] == "failed"
    assert row["attempts"] == 1
    assert row["notified_at"] is not None
    failures = [item for item in sent if "Auto-Draft Failed" in item[1]]
    assert len(failures) == 1
    assert failures[0][0] == ["dp@cytonn.com"]
    assert "synthetic failure for digital_payments" in failures[0][2]


def test_admin_schedule_routes_require_admin_and_trigger_run_now(env, monkeypatch):
    client, app, _, sent, _ = env
    _patch_builders(monkeypatch)

    # Unauthenticated and analyst calls are refused
    assert client.get("/api/admin/schedule").status_code == 401
    analyst_login = client.post("/api/auth/login", json={"email": "fi@cytonn.com", "password": PW}).json()["token"]
    assert client.get("/api/admin/schedule", headers={"Authorization": f"Bearer {analyst_login}"}).status_code == 403

    headers = _admin_headers(client)
    res = client.get("/api/admin/schedule", headers=headers)
    assert res.status_code == 200
    data = res.json()
    assert len(data["assignments"]) == len(SECTIONS)
    assert data["schedule"]["timezone"] == "Africa/Nairobi"

    put_res = client.put(
        "/api/assignments",
        headers=headers,
        json={"assignments": {"fixed_income": "fi@cytonn.com", "equities": "eq@cytonn.com"}},
    )
    assert put_res.status_code == 200
    by_slug = {a["slug"]: a["current_analyst"] for a in put_res.json()["assignments"]}
    assert by_slug["fixed_income"] == "fi@cytonn.com"
    assert by_slug["equities"] == "eq@cytonn.com"

    bad_res = client.put(
        "/api/assignments",
        headers=headers,
        json={"assignments": {"fixed_income": "unknown@cytonn.com"}},
    )
    assert bad_res.status_code == 422

    run_res = client.post("/api/admin/schedule/run-now", headers=headers)
    assert run_res.status_code == 200
    period = run_res.json()["period"]
    _wait_until_settled(app, period, ("digital_payments",))
    assert len(sent) == 1


def test_source_gap_alert_goes_out_once_at_the_saturday_check(env):
    _, app, db_path, sent, _ = env
    auto_store.set_assignments({"equities": "eq@cytonn.com"}, db_path)
    scheduler = app.state.auto_scheduler
    from cytonn_weekly.weekly.week import Week

    week = Week(datetime(2026, 12, 4, tzinfo=NAIROBI_TZ).date())
    period = "Week ending 2026-12-04"

    scheduler._gap_alert(week, period, datetime(2026, 12, 5, 17, 59, tzinfo=NAIROBI_TZ))
    assert sent == []

    scheduler._gap_alert(week, period, datetime(2026, 12, 5, 18, 5, tzinfo=NAIROBI_TZ))
    assert all("Missing Sources" in m[1] for m in sent)
    assert not [m for m in sent if "admin@cytonn.com" in m[0]]          # an admin who holds no section is not written to
    assert all(len(m[0]) == 1 for m in sent)                             # one email per person
    mine = [m for m in sent if m[0] == ["eq@cytonn.com"]]
    assert len(mine) == 1 and "Equities workbook" in mine[0][2] and "KCB IB daily trading report" in mine[0][2]
    assert "Digital Payments" not in mine[0][2] and "Fixed Income:" in mine[0][2]     # a section nobody holds is listed for every analyst
    everyone = "\n".join(m[2] for m in sent)
    assert "CBK Weekly Bulletin" in everyone and "Real Estate snips" in everyone    # unassigned sections reach the analysts
    count = len(sent)

    scheduler._gap_alert(week, period, datetime(2026, 12, 5, 18, 35, tzinfo=NAIROBI_TZ))
    assert len(sent) == count


def test_source_gap_alert_is_retried_when_the_email_fails(env):
    _, app, _, sent, _ = env
    scheduler = app.state.auto_scheduler
    from cytonn_weekly.weekly.week import Week

    week = Week(datetime(2026, 12, 4, tzinfo=NAIROBI_TZ).date())
    scheduler._deps.send_email = lambda *a, **k: False
    scheduler._gap_alert(week, "Week ending 2026-12-04", datetime(2026, 12, 5, 18, 5, tzinfo=NAIROBI_TZ))
    assert sent == []

    scheduler._deps.send_email = lambda to, subject, body: sent.append((to, subject, body)) or True
    scheduler._gap_alert(week, "Week ending 2026-12-04", datetime(2026, 12, 5, 18, 35, tzinfo=NAIROBI_TZ))
    assert sent


def test_late_draft_alert_names_unfinished_sections_once_at_the_saturday_check(env):
    _, app, db_path, sent, _ = env
    auto_store.set_assignments({"fixed_income": "fi@cytonn.com"}, db_path)
    scheduler = app.state.auto_scheduler
    from cytonn_weekly.weekly.week import Week

    week = Week(datetime(2026, 12, 4, tzinfo=NAIROBI_TZ).date())
    period = "Week ending 2026-12-04"
    auto_store.upsert_auto_run(WEEKLY, period, "fixed_income", status="failed", last_error="CBK unreachable", db_path=db_path)

    scheduler._late_alert(week, period, datetime(2026, 12, 5, 11, 59, tzinfo=NAIROBI_TZ))
    assert sent == []

    scheduler._late_alert(week, period, datetime(2026, 12, 5, 12, 5, tzinfo=NAIROBI_TZ))
    assert all("Drafts Pending" in m[1] for m in sent)
    assert not [m for m in sent if "admin@cytonn.com" in m[0]]
    mine = [m for m in sent if m[0] == ["fi@cytonn.com"]]
    assert len(mine) == 1 and "Fixed Income: failed (CBK unreachable)" in mine[0][2]
    assert "Focus" not in "\n".join(m[2] for m in sent)
    count = len(sent)

    scheduler._late_alert(week, period, datetime(2026, 12, 5, 12, 35, tzinfo=NAIROBI_TZ))
    assert len(sent) == count


def test_late_draft_alert_is_retried_when_the_email_fails(env):
    _, app, _, sent, _ = env
    scheduler = app.state.auto_scheduler
    from cytonn_weekly.weekly.week import Week

    week = Week(datetime(2026, 12, 4, tzinfo=NAIROBI_TZ).date())
    scheduler._deps.send_email = lambda *a, **k: False
    scheduler._late_alert(week, "Week ending 2026-12-04", datetime(2026, 12, 5, 12, 5, tzinfo=NAIROBI_TZ))
    assert sent == []

    scheduler._deps.send_email = lambda to, subject, body: sent.append((to, subject, body)) or True
    scheduler._late_alert(week, "Week ending 2026-12-04", datetime(2026, 12, 5, 12, 35, tzinfo=NAIROBI_TZ))
    assert sent


def test_friday_request_saturday_reminders_and_unassigned_ask(env, monkeypatch):
    from api.scheduler import assignment_friday, load_assign_state
    from cytonn_weekly.weekly.week import Week
    from datetime import date

    assert assignment_friday(date(2026, 12, 9)) == date(2026, 12, 11)    # Wednesday: the coming Friday
    assert assignment_friday(date(2026, 12, 11)) == date(2026, 12, 11)   # Friday itself
    assert assignment_friday(date(2026, 12, 12)) == date(2026, 12, 11)   # Saturday: the week still running
    assert assignment_friday(date(2026, 12, 13)) == date(2026, 12, 18)   # Sunday: the next one

    _, app, db_path, _, _ = env
    sent: list[tuple[list[str], str, str]] = []
    scheduler = app.state.auto_scheduler
    scheduler._deps.send_email = lambda to, subject, body: sent.append((to, subject, body)) or True
    auto_store.set_assignments({"equities": "eq@cytonn.com", "digital_payments": "dp@cytonn.com"}, db_path)
    week = Week(date(2026, 12, 11))
    at = lambda day, h, m: datetime(2026, 12, day, h, m, tzinfo=NAIROBI_TZ)

    scheduler._request_emails(week, "Week ending 2026-12-11", at(11, 17, 59))
    assert sent == []                                                    # before 18:00 nothing goes

    scheduler._request_emails(week, "Week ending 2026-12-11", at(11, 18, 0))
    to_eq = [m for m in sent if m[0] == ["eq@cytonn.com"]]
    assert len(to_eq) == 1 and "Action Required: Draft Equities" in to_eq[0][1] and "Reminder" not in to_eq[0][1] and "section=equities" in to_eq[0][2]
    asked = [m for m in sent if "Unassigned Sections" in m[1]]
    assert len(asked) == 1 and "Fixed Income" in asked[0][2] and "Equities" not in asked[0][2] and "Focus" not in asked[0][2]

    scheduler._request_emails(week, "Week ending 2026-12-11", at(11, 18, 30))
    assert len(sent) == 2                                                # a second tick repeats nothing

    scheduler._request_emails(week, "Week ending 2026-12-11", at(12, 9, 5))
    reminders = [m for m in sent if "Reminder" in m[1]]
    assert len(reminders) == 1 and reminders[0][0] == ["eq@cytonn.com"]
    scheduler._request_emails(week, "Week ending 2026-12-11", at(12, 9, 40))
    assert len([m for m in sent if "Reminder" in m[1]]) == 1             # once per reminder time
    scheduler._request_emails(week, "Week ending 2026-12-11", at(12, 15, 5))
    assert len([m for m in sent if "Reminder" in m[1]]) == 2
    assert set(load_assign_state(scheduler._deps.root, week)["reminded"]) == {"09:00", "15:00"}
    assert not [m for m in sent if m[0] == ["dp@cytonn.com"]]            # Digital Payments needs no input: no "time to draft"


@pytest.mark.parametrize("slug,files", [
    ("fixed_income", ["fi_workbook.xlsx"]),
    ("equities", ["equities_workbook.xlsx"] + [f"kcb_daily_2026-12-{d:02d}.pdf" for d in range(7, 12)]),
    ("real_estate", None),
])
def test_reminders_stop_once_a_section_is_opened_and_its_files_are_in(env, monkeypatch, slug, files):
    from api import scheduler as sched
    from cytonn_weekly.weekly import inputs as weekly_inputs
    from cytonn_weekly.weekly.week import Week
    from datetime import date

    _, app, db_path, _, _ = env
    sent: list[tuple[list[str], str, str]] = []
    scheduler = app.state.auto_scheduler
    scheduler._deps.send_email = lambda to, subject, body: sent.append((to, subject, body)) or True
    auto_store.set_assignments({slug: "eq@cytonn.com"}, db_path)
    week = Week(date(2026, 12, 11))
    at = lambda day, h, m: datetime(2026, 12, day, h, m, tzinfo=NAIROBI_TZ)
    reminders = lambda: [m for m in sent if "Reminder" in m[1]]
    root = scheduler._deps.root

    scheduler._request_emails(week, "Week ending 2026-12-11", at(11, 18, 0))
    sched.mark_opened(root, week, slug, at(11, 19, 0))
    scheduler._request_emails(week, "Week ending 2026-12-11", at(12, 9, 5))
    assert len(reminders()) == 1                                         # opened, but its files are not in: still chased

    if files is None:
        monkeypatch.setattr(sched.snip_store, "list_snips", lambda *a, **k: ["snip"])
    else:
        folder = weekly_inputs.week_dir(week, root)
        folder.mkdir(parents=True, exist_ok=True)
        for name in files:
            (folder / name).write_bytes(b"x")
    scheduler._request_emails(week, "Week ending 2026-12-11", at(12, 15, 5))
    assert len(reminders()) == 1                                         # opened and everything in: no more reminders
    assert sched.load_assign_state(root, week)["opened"] == {slug: at(11, 19, 0).isoformat(timespec="seconds")}
