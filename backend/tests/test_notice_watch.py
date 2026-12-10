from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from cytonn_weekly import db as database
from cytonn_weekly.fixed_income import cbk_auctions
from cytonn_weekly.fixed_income import notice_store
from cytonn_weekly.fixed_income import weekly as fiw
from cytonn_weekly.fixed_income.notice_progress import Progress

from api.main import create_app
from api.notice_watch import NoticeWatcher
from test_tbill_notice import NOW as TBILL_NOW, PREV as TBILL_PREV
from test_tbond_notice import CPI_NOV, DEC, HISTORY

EAT = ZoneInfo("Africa/Nairobi")


@pytest.fixture(autouse=True)
def no_listing_calls(monkeypatch):
    monkeypatch.setattr(cbk_auctions, "list_result_links", lambda kind, *a, **k: [])


def _user(db_path):
    conn = database.open_db(db_path)
    try:
        with conn.transaction():
            conn.insert("INSERT INTO users (email, name, role, created_at) VALUES (?, ?, ?, ?)",
                        ("fi@cytonn.test", "Fiona", "analyst", "2026-12-01T00:00:00"), "user_id")
    finally:
        conn.close()


def _watcher(tmp_path, fetchers, mails, *, skip_bootstrap=True):
    app = create_app(db_path=tmp_path / "app.db", inputs_root=tmp_path / "inputs", fi_fetchers=fetchers,
                     send_email=lambda to, subject, body: mails.append((to, subject, body)) or True)
    _user(tmp_path / "app.db")
    root = tmp_path / "inputs"
    if skip_bootstrap:
        notice_store.directory(root).mkdir(parents=True, exist_ok=True)
        for kind in notice_store.MODULES:
            notice_store.bootstrap_kind(kind, [], root, datetime(2026, 11, 1, tzinfo=EAT))
    return NoticeWatcher(app.state.auto_scheduler._deps), app


def test_progress_records_each_step_with_its_outcome():
    seen = []
    p = Progress(lambda steps: seen.append([s["status"] for s in steps]))
    with p.step("one") as s:
        s["detail"] = "fine"
    try:
        with p.step("two"):
            raise ValueError("boom")
    except ValueError:
        pass
    p.note("three", "skipped")
    assert [s["status"] for s in p.steps] == ["done", "failed", "skipped"] and p.steps[1]["detail"] == "boom"
    assert seen[0] == ["running"] and seen[1] == ["done"]


def test_a_new_bond_result_is_emailed_once_with_the_word_file(tmp_path):
    mails = []
    fetchers = fiw.Fetchers(tbonds=lambda start, end: {"auctions": [DEC]}, cpi=lambda month: CPI_NOV,
                            tbill_results=lambda start, end, folder: {"auctions": []},
                            tbond_history=lambda start, end, folder: HISTORY)
    watcher, app = _watcher(tmp_path, fetchers, mails)
    got = watcher.tick(now=datetime(2026, 12, 14, 20, 30, tzinfo=EAT))
    assert got == ["tbond:2026-12-14"] and len(mails) == 1
    assert "2026-12-14" in mails[0][1] and "/tbond-notice?day=2026-12-14" in mails[0][2]
    assert notice_store.docx_path("tbond", "2026-12-14", watcher._deps.root).is_file()
    assert watcher.tick(now=datetime(2026, 12, 14, 21, 0, tzinfo=EAT)) == [] and len(mails) == 1


def test_the_watcher_stays_quiet_at_weekends_and_in_the_small_hours(tmp_path):
    mails = []
    fetchers = fiw.Fetchers(tbonds=lambda start, end: {"auctions": [DEC]}, cpi=lambda month: CPI_NOV,
                            tbill_results=lambda start, end, folder: {"auctions": []}, tbond_history=lambda start, end, folder: HISTORY)
    watcher, _ = _watcher(tmp_path, fetchers, mails)
    assert watcher.tick(now=datetime(2026, 12, 13, 12, 0, tzinfo=EAT)) == []
    assert watcher.tick(now=datetime(2026, 12, 14, 3, 0, tzinfo=EAT)) == []
    assert mails == []


def test_a_failed_email_is_tried_again_and_a_t_bill_result_is_announced(tmp_path):
    results = iter([False, True, True])
    mails = []
    fetchers = fiw.Fetchers(tbonds=lambda start, end: {"auctions": []}, cpi=lambda month: CPI_NOV,
                            tbill_results=lambda start, end, folder: {"auctions": [TBILL_NOW, TBILL_PREV]},
                            tbill_streak=lambda start, end, folder: {"auctions": []})
    app = create_app(db_path=tmp_path / "app.db", inputs_root=tmp_path / "inputs", fi_fetchers=fetchers,
                     send_email=lambda to, subject, body: mails.append(subject) or next(results))
    _user(tmp_path / "app.db")
    root = tmp_path / "inputs"
    notice_store.directory(root).mkdir(parents=True, exist_ok=True)
    for kind in notice_store.MODULES:
        notice_store.bootstrap_kind(kind, [], root, datetime(2026, 11, 1, tzinfo=EAT))
    watcher = NoticeWatcher(app.state.auto_scheduler._deps)
    assert watcher.tick(now=datetime(2026, 12, 8, 18, 0, tzinfo=EAT)) == []
    assert watcher.tick(now=datetime(2026, 12, 8, 18, 15, tzinfo=EAT)) == ["tbill:2026-12-07"]
    assert len(mails) == 2 and "T-bill performance" in mails[1]


def test_the_history_lists_saved_notices_newest_first_with_what_was_emailed(tmp_path):
    from datetime import datetime
    from fastapi.testclient import TestClient
    from api.main import create_app
    from cytonn_weekly.fixed_income import notice_store

    root = tmp_path / "inputs"
    folder = notice_store.directory(root)
    folder.mkdir(parents=True)
    for kind, day in (("tbill", "2026-12-03"), ("tbill", "2026-12-10"), ("tbond", "2026-12-09")):
        (folder / f"{kind}_{day}.docx").write_bytes(b"x")
    notice_store.mark_sent("tbill", "2026-12-03", ["c.otieno@cytonn.com"], root, datetime(2026, 12, 3, 16, 0))
    client = TestClient(create_app(db_path=tmp_path / "app.db", inputs_root=root))

    rows = client.get("/api/notices/tbill/history").json()["notices"]
    assert [r["value_date"] for r in rows] == ["2026-12-10", "2026-12-03"]
    assert rows[0]["emailed_at"] is None and rows[0]["emailed_to"] == []
    assert rows[1]["emailed_to"] == ["c.otieno@cytonn.com"]
    assert client.get(rows[1]["docx_url"]).status_code == 200
    assert [r["value_date"] for r in client.get("/api/notices/tbond/history").json()["notices"]] == ["2026-12-09"]
    assert client.get("/api/notices/other/history").status_code == 404


def test_first_run_marks_already_published_auctions_as_seen_without_emailing(tmp_path):
    mails = []
    fetchers = fiw.Fetchers(tbonds=lambda start, end: {"auctions": [DEC]}, cpi=lambda month: CPI_NOV,
                            tbill_results=lambda start, end, folder: {"auctions": [TBILL_NOW, TBILL_PREV]},
                            tbill_streak=lambda start, end, folder: {"auctions": []},
                            tbond_history=lambda start, end, folder: HISTORY)
    watcher, _ = _watcher(tmp_path, fetchers, mails, skip_bootstrap=False)
    first = watcher.tick(now=datetime(2026, 12, 14, 20, 30, tzinfo=EAT))
    assert first == [] and mails == []
    assert notice_store.bootstrap_done("tbond", watcher._deps.root)
    assert notice_store.bootstrap_done("tbill", watcher._deps.root)
    boot = notice_store.load_bootstrap(watcher._deps.root)
    assert "2026-12-14" in boot["tbond"]["seen"]
    assert "2026-12-07" in boot["tbill"]["seen"]
    second = watcher.tick(now=datetime(2026, 12, 14, 20, 45, tzinfo=EAT))
    assert second == [] and mails == []


def test_a_new_auction_after_bootstrap_is_still_emailed(tmp_path):
    auctions = {"tbond": [DEC]}
    mails = []
    fetchers = fiw.Fetchers(tbonds=lambda start, end: {"auctions": auctions["tbond"]}, cpi=lambda month: CPI_NOV,
                            tbill_results=lambda start, end, folder: {"auctions": []},
                            tbond_history=lambda start, end, folder: HISTORY)
    watcher, _ = _watcher(tmp_path, fetchers, mails, skip_bootstrap=False)
    watcher.tick(now=datetime(2026, 12, 14, 20, 30, tzinfo=EAT))
    assert mails == []
    later_bond = {**DEC, "value_date": "2026-12-16", "url": "https://cbk.test/d16.pdf"}
    auctions["tbond"] = [DEC, later_bond]
    got = watcher.tick(now=datetime(2026, 12, 16, 20, 30, tzinfo=EAT))
    assert got == ["tbond:2026-12-16"] and len(mails) == 1


def test_a_result_dated_after_today_is_found_and_the_look_is_recorded(tmp_path):
    from datetime import date
    now_auction = {**TBILL_NOW, "value_date": "2026-12-14"}
    prev_auction = {**TBILL_PREV, "value_date": "2026-12-07"}
    asked = []

    def results(start, end, folder):
        asked.append((start, end))
        return {"auctions": [a for a in (now_auction, prev_auction) if start <= date.fromisoformat(a["value_date"]) <= end]}

    mails = []
    fetchers = fiw.Fetchers(tbonds=lambda start, end: {"auctions": []}, cpi=lambda month: CPI_NOV, tbill_results=results,
                            tbill_streak=lambda start, end, folder: {"auctions": []})
    watcher, app = _watcher(tmp_path, fetchers, mails)
    root = tmp_path / "inputs"
    notice_store.bootstrap_kind("tbill", ["2026-12-07"], root, datetime(2026, 12, 9, tzinfo=EAT))

    assert watcher.tick(now=datetime(2026, 12, 10, 18, 0, tzinfo=EAT)) == ["tbill:2026-12-14"]
    assert asked[0][1] >= date(2026, 12, 14)
    checks = notice_store.load_checks(root)
    assert checks["tbill"]["state"] == "emailed" and "2026-12-14" in checks["tbill"]["detail"]
    assert checks["tbond"]["state"] == "waiting"

    from fastapi.testclient import TestClient
    body = TestClient(app).get("/api/notices/tbill/status").json()
    assert body["check"]["state"] == "emailed" and TestClient(app).get("/api/notices/other/status").status_code == 404


def test_a_failed_look_is_recorded_with_its_reason(tmp_path):
    def broken(start, end, folder):
        raise RuntimeError("CBK did not answer")

    fetchers = fiw.Fetchers(tbonds=lambda start, end: {"auctions": []}, cpi=lambda month: CPI_NOV, tbill_results=broken)
    watcher, _ = _watcher(tmp_path, fetchers, [])
    watcher.tick(now=datetime(2026, 12, 10, 18, 0, tzinfo=EAT))
    check = notice_store.load_checks(tmp_path / "inputs")["tbill"]
    assert check["state"] == "error" and "CBK did not answer" in check["detail"]


def _admin(db_path):
    conn = database.open_db(db_path)
    try:
        with conn.transaction():
            conn.insert("INSERT INTO users (email, name, role, created_at) VALUES (?, ?, ?, ?)",
                        ("admin@cytonn.test", "Ada", "admin", "2026-12-01T00:00:00"), "user_id")
    finally:
        conn.close()


def _link_watcher(tmp_path, listing, mails, *, tbills=None):
    fetchers = fiw.Fetchers(tbonds=lambda start, end: {"auctions": []}, cpi=lambda month: CPI_NOV,
                            tbill_results=lambda start, end, folder: {"auctions": tbills or []},
                            result_links=lambda kind: list(listing[kind]), tbill_streak=lambda start, end, folder: {"auctions": []})
    watcher, app = _watcher(tmp_path, fetchers, mails)
    _admin(tmp_path / "app.db")
    return watcher


def test_a_new_results_file_the_date_look_cannot_place_is_reported_to_the_admins_once(tmp_path):
    listing = {"tbill": ["https://cbk.test/old.pdf"], "tbond": []}
    mails = []
    watcher = _link_watcher(tmp_path, listing, mails)
    root = tmp_path / "inputs"
    when = datetime(2026, 12, 10, 18, 0, tzinfo=EAT)

    assert watcher.tick(now=when) == [] and mails == []
    assert notice_store.handled_links("tbill", root) == {"https://cbk.test/old.pdf"}

    listing["tbill"].insert(0, "https://cbk.test/0001_9999.pdf")
    watcher.tick(now=when.replace(minute=15))
    assert len(mails) == 1 and mails[0][0] == ["admin@cytonn.test"] and "0001_9999.pdf" in mails[0][2]
    assert notice_store.load_checks(root)["tbill"]["state"] == "unplaced"

    watcher.tick(now=when.replace(minute=30))
    assert len(mails) == 1


def test_a_new_file_the_date_look_did_find_is_not_reported_as_unplaced(tmp_path):
    from datetime import date
    auction = {**TBILL_NOW, "value_date": "2026-12-10", "url": "https://cbk.test/DATED-10-12-2026.pdf"}
    listing = {"tbill": [], "tbond": []}
    mails = []
    watcher = _link_watcher(tmp_path, listing, mails, tbills=[auction, {**TBILL_PREV, "value_date": "2026-12-03"}])
    notice_store.bootstrap_kind("tbill", ["2026-12-03"], tmp_path / "inputs", datetime(2026, 12, 9, tzinfo=EAT))
    watcher.tick(now=datetime(2026, 12, 10, 18, 0, tzinfo=EAT))
    listing["tbill"].insert(0, auction["url"])
    watcher.tick(now=datetime(2026, 12, 10, 18, 15, tzinfo=EAT))
    assert not any("not recognised" in m[1] for m in mails)


def test_tap_sale_and_buyback_files_are_not_reported(tmp_path):
    listing = {"tbill": [], "tbond": []}
    mails = []
    watcher = _link_watcher(tmp_path, listing, mails)
    watcher.tick(now=datetime(2026, 12, 10, 18, 0, tzinfo=EAT))
    listing["tbond"] += ["https://cbk.test/TAP-SALE-RESULTS-DATED-10-12-2026.pdf", "https://cbk.test/BUYBACK-DATED-10-12-2026.pdf"]
    watcher.tick(now=datetime(2026, 12, 10, 18, 15, tzinfo=EAT))
    assert not any("not recognised" in m[1] for m in mails)


def test_the_real_bond_look_reads_through_the_kept_files(tmp_path, monkeypatch):
    from cytonn_weekly.fixed_income import net_borrowing
    seen = []
    monkeypatch.setattr(cbk_auctions, "fetch_period_tbonds",
                        lambda start, end, get=None, post=None: seen.append(get) or {"auctions": []})
    app = create_app(db_path=tmp_path / "app.db", inputs_root=tmp_path / "inputs")
    watcher = NoticeWatcher(app.state.auto_scheduler._deps)
    assert watcher._deps.fi_fetchers is None
    watcher._published_all("tbond", datetime(2026, 12, 10, tzinfo=EAT).date(), tmp_path / "results")
    assert seen and getattr(seen[0], "__self__", None).__class__ is net_borrowing.ResultsCache
