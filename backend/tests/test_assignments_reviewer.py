from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

import pytest

from api import auth
from cytonn_weekly import db as database
from cytonn_weekly.report_sections import SECTIONS
from tests.test_auto_scheduler import PW, env, _admin_headers  # noqa: F401


def _add_reviewer(db_path):
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    conn = database.open_db(db_path)
    try:
        with conn.transaction():
            conn.insert(
                "INSERT INTO users (email, name, role, password_hash, password_set_at, created_at) VALUES (?, ?, 'reviewer', ?, ?, ?)",
                ("rev@cytonn.com", "Rita Reviewer", auth._hash_password(PW), now, now), "user_id")
    finally:
        conn.close()


def _headers(client, email):
    res = client.post("/api/auth/login", json={"email": email, "password": PW})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['token']}"}


def test_reviewer_assigns_and_the_analyst_is_emailed_at_once(env):
    client, app, db_path, _, _ = env
    sent: list[tuple[list[str], str, str]] = []
    app.state.auto_scheduler._deps.send_email = lambda to, subject, body: sent.append((to, subject, body)) or True
    _add_reviewer(db_path)
    headers = _headers(client, "rev@cytonn.com")

    got = client.get("/api/assignments", headers=headers).json()
    assert {a["email"] for a in got["analysts"]} == {"fi@cytonn.com", "eq@cytonn.com", "dp@cytonn.com"}
    assert set(got["required"]) == {s.slug for s in SECTIONS}
    assert got["required"]["equities"] and got["required"]["focus"] == []

    sent.clear()
    res = client.put("/api/assignments", headers=headers, json={"assignments": {"equities": "eq@cytonn.com"}})
    assert res.status_code == 200
    assert res.json()["emailed"] == ["equities"]
    assert len(sent) == 1
    to, subject, body = sent[0]
    assert to == ["eq@cytonn.com"] and "Equities" in subject
    assert "Rita Reviewer" in body and "workbook" in body.lower()

    sent.clear()   # the same assignment again sends nothing
    client.put("/api/assignments", headers=headers, json={"assignments": {"equities": "eq@cytonn.com"}})
    assert sent == []


def test_assignment_routes_refuse_analysts_and_anonymous_but_admin_may(env):
    client, _, _, _, _ = env
    assert client.get("/api/assignments").status_code == 401
    analyst = _headers(client, "fi@cytonn.com")
    assert client.get("/api/assignments", headers=analyst).status_code == 403
    assert client.put("/api/assignments", headers=analyst, json={"assignments": {}}).status_code == 403
    assert client.get("/api/assignments", headers=_admin_headers(client)).status_code == 200


def test_admin_can_add_a_reviewer(env):
    client, _, _, _, _ = env
    res = client.post("/api/auth/users", headers=_admin_headers(client),
                      json={"email": "new.rev@cytonn.com", "name": "New Rev", "role": "reviewer"})
    assert res.status_code == 201 and res.json()["role"] == "reviewer"


def test_old_users_table_is_widened_with_every_row_kept(tmp_path):
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.executescript("""
        CREATE TABLE users (
            user_id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT NOT NULL UNIQUE COLLATE NOCASE,
            name TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'analyst' CHECK (role IN ('admin', 'analyst')),
            password_hash TEXT, invite_token TEXT, invite_sent_at TEXT, password_set_at TEXT,
            created_at TEXT NOT NULL);
        INSERT INTO users (email, name, role, created_at) VALUES ('a@x.com', 'A', 'admin', 't'), ('b@x.com', 'B', 'analyst', 't');
    """)
    conn.commit()
    conn.close()
    database.init_db(path)
    c = database.open_db(path)
    try:
        assert [r["email"] for r in c.execute("SELECT email FROM users ORDER BY user_id")] == ["a@x.com", "b@x.com"]
        c.execute("INSERT INTO users (email, name, role, created_at) VALUES ('r@x.com', 'R', 'reviewer', 't')")
    finally:
        c.close()
    database.init_db(path)   # a second run changes nothing


@pytest.mark.parametrize("require_auth", ["", "1"])
def test_reviewer_is_refused_on_every_other_api_area(env, monkeypatch, require_auth):
    monkeypatch.setenv("CYTONN_REQUIRE_AUTH", require_auth)
    client, _, db_path, _, _ = env
    _add_reviewer(db_path)
    reviewer = _headers(client, "rev@cytonn.com")
    assert client.get("/api/config", headers=reviewer).status_code == 403
    assert client.get("/api/assignments", headers=reviewer).status_code == 200
    assert client.get("/api/config", headers=_headers(client, "fi@cytonn.com")).status_code == 200
    assert client.get("/api/config", headers=_admin_headers(client)).status_code == 200


def test_a_section_with_no_files_is_not_described_as_analyst_written_unless_it_is(env):
    client, app, db_path, _, _ = env
    sent: list[tuple[list[str], str, str]] = []
    app.state.auto_scheduler._deps.send_email = lambda to, subject, body: sent.append((to, subject, body)) or True
    _add_reviewer(db_path)
    headers = _headers(client, "rev@cytonn.com")
    got = client.get("/api/assignments", headers=headers).json()
    assert got["writes_own"] == ["focus"] and got["required"]["digital_payments"] == []
    client.put("/api/assignments", headers=headers, json={"assignments": {"digital_payments": "dp@cytonn.com", "focus": "eq@cytonn.com"}})
    bodies = {m[0][0]: m[2] for m in sent}
    assert "need not send any files" in bodies["dp@cytonn.com"]
    assert "Open the app" not in bodies["dp@cytonn.com"]
    assert "write this section yourself" in bodies["eq@cytonn.com"]


def _saved_dp_review(db_path, provider=None):
    from cytonn_weekly.review import store as review_store
    from tests.review_helpers import make_review
    review = make_review(provider=provider)
    review.report_type, review.period = "weekly", "Week ending 2026-12-04"
    review_store.save_review(review, db_path=db_path)
    return review


def test_approving_a_section_emails_its_word_file_to_the_assigned_analyst(env):
    import time
    from cytonn_weekly import auto_store
    client, app, db_path, _, _ = env
    sent: list = []
    app.state.auto_scheduler._deps.send_email = lambda to, subject, body, **kw: sent.append((to, subject, body, kw)) or True
    auto_store.set_assignments({"digital_payments": "dp@cytonn.com"}, db_path)
    review = _saved_dp_review(db_path)

    res = client.post(f"/api/reviews/{review.run_id}/decide",
                      json={"decision": "approved", "acknowledged_flagged": review.flagged_count})
    assert res.status_code == 200, res.text
    deadline = time.monotonic() + 20
    while not sent and time.monotonic() < deadline:
        time.sleep(0.05)
    assert len(sent) == 1
    to, subject, _, kw = sent[0]
    assert to == ["dp@cytonn.com"] and "Digital Payments approved" in subject
    (path,) = kw["attachments"]
    assert path.suffix == ".docx" and path.is_file()


def test_no_email_for_a_dev_draft_or_an_unassigned_section(env):
    from api.approved_mail import email_approved_section
    from cytonn_weekly import auto_store
    from tests.review_helpers import LocalFakeProvider
    _, app, db_path, _, _ = env
    deps = app.state.auto_scheduler._deps
    sent: list = []
    deps.send_email = lambda *a, **kw: sent.append(a) or True

    review = _saved_dp_review(db_path)
    review.decide("approved", review.flagged_count)
    assert email_approved_section(deps, review) is False          # nobody assigned

    auto_store.set_assignments({"digital_payments": "dp@cytonn.com"}, db_path)
    dev = _saved_dp_review(db_path, provider=LocalFakeProvider())
    dev.decide("approved", dev.flagged_count)
    assert email_approved_section(deps, dev) is False             # a dev-mode draft never leaves
    assert sent == []


def test_fixed_income_asks_for_its_workbook_but_never_for_the_bulletin(env):
    client, app, db_path, _, _ = env
    sent: list = []
    app.state.auto_scheduler._deps.send_email = lambda to, subject, body, **kw: sent.append((to, subject, body)) or True
    _add_reviewer(db_path)
    headers = _headers(client, "rev@cytonn.com")
    assert client.get("/api/assignments", headers=headers).json()["required"]["fixed_income"] == ["Fixed income workbook"]
    client.put("/api/assignments", headers=headers, json={"assignments": {"fixed_income": "fi@cytonn.com", "equities": "eq@cytonn.com"}})
    bodies = {m[0][0]: m[2] for m in sent}
    assert "Fixed income workbook" in bodies["fi@cytonn.com"] and "Bulletin" not in bodies["fi@cytonn.com"]
    assert "Bulletin" not in bodies["eq@cytonn.com"] and "workbook" in bodies["eq@cytonn.com"].lower()
    assert all("nestaai" not in body and "/overview" not in body for body in bodies.values())


def test_fixed_income_waits_for_its_workbook_until_the_cutoff(env, monkeypatch):
    from datetime import date, datetime
    from api.scheduler import NAIROBI_TZ
    from cytonn_weekly.weekly import inputs as weekly_inputs
    from cytonn_weekly.weekly.week import Week
    from tests import weekly_helpers as wh
    _, app, _, _, _ = env
    scheduler = app.state.auto_scheduler
    week = Week(date(2026, 12, 4))
    monkeypatch.setattr(weekly_inputs.WeeklyInputs, "bulletin", property(lambda self: object()))
    friday_night = datetime(2026, 12, 4, 22, 0, tzinfo=NAIROBI_TZ)
    dp_at, cutoff = datetime(2026, 12, 5, 0, 15, tzinfo=NAIROBI_TZ), datetime(2026, 12, 5, 8, 0, tzinfo=NAIROBI_TZ)
    ready = lambda now: scheduler._section_ready("fixed_income", week, now, dp_at, cutoff, force=False)
    assert ready(friday_night) is False                                  # the bulletin is there, the workbook is not
    assert ready(cutoff) is True                                         # the cutoff starts it anyway
    weekly_inputs.store(week, "fi_workbook", wh.fi_workbook_bytes(week), "FI.xlsx", scheduler._deps.root)
    assert ready(friday_night) is True
