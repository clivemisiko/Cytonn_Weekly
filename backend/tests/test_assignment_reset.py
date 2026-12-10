from datetime import datetime
from zoneinfo import ZoneInfo

from cytonn_weekly import auto_store, db as database
from cytonn_weekly.report_sections import SECTIONS

from api.main import create_app

EAT = ZoneInfo("Africa/Nairobi")


def _setup(tmp_path):
    mails = []
    app = create_app(db_path=tmp_path / "app.db", inputs_root=tmp_path / "inputs",
                     send_email=lambda to, subject, body: mails.append((to, subject, body)) or True)
    conn = database.open_db(tmp_path / "app.db")
    try:
        with conn.transaction():
            for email, role in (("fi@x.test", "analyst"), ("rev@x.test", "reviewer")):
                conn.insert("INSERT INTO users (email, name, role, created_at) VALUES (?, ?, ?, ?)",
                            (email, email.split("@")[0], role, "2026-12-01T00:00:00"), "user_id")
    finally:
        conn.close()
    return app.state.auto_scheduler, mails, tmp_path / "app.db"


def _assigned(db):
    return {a["slug"]: a["current_analyst"] for a in auto_store.list_assignments(db)}


def test_assignments_clear_on_sunday_and_the_reviewers_are_asked_on_monday(tmp_path):
    sched, mails, db = _setup(tmp_path)
    auto_store.set_assignments({"fixed_income": "fi@x.test"}, db)
    sched.reset_assignments(datetime(2026, 12, 10, 15, 0, tzinfo=EAT))          # first run only notes the week
    assert _assigned(db)["fixed_income"] == "fi@x.test"
    sched.reset_assignments(datetime(2026, 12, 12, 23, 59, tzinfo=EAT))         # Saturday night: still the week's
    assert _assigned(db)["fixed_income"] == "fi@x.test"
    sched.reset_assignments(datetime(2026, 12, 13, 0, 5, tzinfo=EAT))           # Sunday
    assert not _assigned(db)["fixed_income"] and mails == []
    sched.reset_assignments(datetime(2026, 12, 14, 7, 59, tzinfo=EAT))
    assert mails == []
    sched.reset_assignments(datetime(2026, 12, 14, 8, 0, tzinfo=EAT))           # Monday 08:00
    assert len(mails) == 1 and mails[0][0] == ["rev@x.test"]
    assert all(spec.title in mails[0][2] for spec in SECTIONS) and "2026-12-18" in mails[0][2]
    auto_store.set_assignments({"fixed_income": "fi@x.test"}, db)
    sched.reset_assignments(datetime(2026, 12, 14, 9, 0, tzinfo=EAT))           # once only, and a new assignment stands
    assert len(mails) == 1 and _assigned(db)["fixed_income"] == "fi@x.test"
    sched.reset_assignments(datetime(2026, 12, 20, 0, 1, tzinfo=EAT))           # the next Sunday clears again
    assert not _assigned(db)["fixed_income"]
