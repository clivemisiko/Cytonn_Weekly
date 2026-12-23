import json
import os
import time
import re
import shutil
import smtplib
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("CYTONN_DATA_DIR", str(tmp_path))
    for k in ("CYTONN_JWT_SECRET", "CYTONN_REQUIRE_AUTH", "CYTONN_AUTO_DRAFT_ENABLED", "CYTONN_SMTP_HOST", "CYTONN_SMTP_EMAIL", "CYTONN_NOTICE_WATCH", "CYTONN_LLM_PROVIDER", "EXA_API_KEY", "CYTONN_LOCAL_MODEL"):
        monkeypatch.delenv(k, raising=False)
    sys.modules.pop("server", None)
    import importlib

    import cytonn_weekly.paths as paths

    monkeypatch.setattr(paths, "DATA_DIR", tmp_path)
    server = importlib.import_module("server")
    import mmf

    monkeypatch.setattr(mmf, "ROOT", tmp_path / "main" / "inputs" / "weekly")   # never the main tool's real data
    for name, sub in (("DATA", ""), ("DB", "agentic.db"), ("ROOT", "inputs/weekly"), ("SNIPS", "inputs/snips"), ("EXPORTS", "exports")):
        monkeypatch.setattr(server, name, tmp_path / sub if sub else tmp_path)
    from fastapi.testclient import TestClient

    return server, TestClient(server.create_app(load_dotenv=False))


def friday() -> str:
    d = date.today() - timedelta(days=1)
    return (d - timedelta(days=(d.weekday() - 4) % 7)).isoformat()


def test_never_the_hosted_database():
    import server

    assert os.environ["CYTONN_DATABASE_URL"] == ""


def test_plan_covers_the_five_sections(client):
    _, c = client
    got = c.get(f"/api/plan/{friday()}").json()
    assert [s["slug"] for s in got["sections"]] == ["fixed_income", "equities", "real_estate", "digital_payments", "focus"]
    assert got["suggested"] in {s["slug"] for s in got["sections"]}
    fi = next(s for s in got["sections"] if s["slug"] == "fixed_income")
    assert "CBK Weekly Bulletin" not in fi["needs"]   # the tool fetches it, so it is never counted as an ask


@pytest.mark.parametrize("week,title", [("2026-12-10", "A week ends on a Friday"), ("not-a-date", "That isn't a date I can read"),
                                        ("2099-01-02", "That week hasn't started yet")])
def test_bad_weeks_are_cards(client, week, title):
    _, c = client
    res = c.get(f"/api/plan/{week}")
    assert res.status_code == 422 and res.json()["detail"]["card"]["title"] == title


def test_no_model_is_a_card_and_blocks_a_draft(client):
    _, c = client
    assert c.get("/api/hello").json()["problem"]["title"] == "No drafting model is switched on"
    res = c.post(f"/api/draft/{friday()}/equities")
    assert res.status_code == 409 and res.json()["detail"]["card"]["command"] == "CYTONN_LLM_PROVIDER=local"


def test_refused_value_names_the_range(client):
    _, c = client
    res = c.post(f"/api/form/{friday()}", json={"fields": {"placements": "95"}})
    card = res.json()["detail"]["card"]
    assert res.status_code == 422 and "1 to 40" in card["why"]


def test_wrong_file_is_a_card(client):
    _, c = client
    res = c.post(f"/api/upload/{friday()}/equities_workbook?filename=notes.xlsx", content=b"not a workbook")
    assert res.status_code == 422 and res.json()["detail"]["card"]["title"] == "I couldn't use notes.xlsx"


def test_unknown_section_and_lost_draft(client):
    _, c = client
    assert c.get(f"/api/asks/{friday()}/summary").json()["detail"]["card"]["title"] == "I don't draft that section"
    assert c.get("/api/draft/nope").json()["detail"]["card"]["title"] == "I lost track of that draft"


def test_nothing_to_download_is_a_card(client):
    _, c = client
    res = c.get(f"/api/download/{friday()}/digital_payments")
    assert res.status_code == 409 and res.json()["detail"]["card"]["actions"][0]["do"] == "draft:digital_payments"


def test_a_finished_draft_is_filed_under_its_week_and_downloads(client, monkeypatch):
    server, c = client
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend" / "tests"))
    from types import SimpleNamespace

    from review_helpers import make_review

    monkeypatch.setattr(server.report_sections, "spec_for", lambda t, s: SimpleNamespace(build=lambda ctx: make_review()))
    monkeypatch.setattr(server, "setup_problem", lambda: None)
    week = friday()
    draft_id = c.post(f"/api/draft/{week}/digital_payments").json()["id"]
    for _ in range(200):
        state = c.get(f"/api/draft/{draft_id}").json()
        if state["state"] != "drafting":
            break
        import time

        time.sleep(0.05)
    assert state["state"] == "done", state
    assert state["result"]["counts"]["clean"] > 0
    res = c.get(f"/api/download/{week}/digital_payments")
    assert res.status_code == 200 and res.content[:2] == b"PK"


def test_a_second_click_follows_the_draft_and_a_full_house_queues(client, monkeypatch):
    import threading
    from types import SimpleNamespace

    server, c = client
    gate = threading.Event()

    def build(ctx):
        gate.wait(10)
        raise RuntimeError("stopped by the test")

    monkeypatch.setattr(server.report_sections, "spec_for", lambda t, s: SimpleNamespace(build=build))
    monkeypatch.setattr(server, "setup_problem", lambda: None)
    monkeypatch.setattr(server, "BUSY", threading.BoundedSemaphore(1))   # one seat and one place in the queue
    monkeypatch.setattr(server, "draft_queue_max", lambda: 1)
    week = friday()
    first = c.post(f"/api/draft/{week}/digital_payments").json()
    try:
        again = c.post(f"/api/draft/{week}/digital_payments").json()
        assert again == {"id": first["id"], "already": True}
        waiting = c.post(f"/api/draft/{week}/equities").json()
        assert waiting["queued"] and waiting["position"] == 1
        assert c.post(f"/api/draft/{week}/equities").json() == {"id": waiting["id"], "already": True}
        state = c.get(f"/api/draft/{waiting['id']}").json()
        assert state["state"] == "queued" and state["ahead"] == 0
        full = c.post(f"/api/draft/{week}/real_estate")
        assert full.status_code == 429 and "queue is full" in full.json()["detail"]["card"]["title"]
        assert c.get("/api/active").json()["id"] == first["id"]
    finally:
        gate.set()
    deadline = time.time() + 10
    while c.get(f"/api/draft/{waiting['id']}").json()["state"] != "failed" and time.time() < deadline:
        time.sleep(0.1)
    assert c.get(f"/api/draft/{waiting['id']}").json()["state"] == "failed"   # the seat freed, the waiting draft ran


def test_a_stuck_draft_gives_up_its_seat_after_an_hour(client, monkeypatch):
    import threading
    from types import SimpleNamespace

    server, c = client
    gate = threading.Event()
    saved = []
    monkeypatch.setattr(server.report_sections, "spec_for", lambda t, s: SimpleNamespace(build=lambda ctx: gate.wait(10) or saved.append(1)))
    monkeypatch.setattr(server, "setup_problem", lambda: None)
    monkeypatch.setattr(server, "BUSY", threading.BoundedSemaphore(1))
    week = friday()
    stuck = c.post(f"/api/draft/{week}/digital_payments").json()["id"]
    assert c.post(f"/api/draft/{week}/equities").json()["queued"]            # an hour has not passed: it waits
    server.QUEUE.clear()
    server.DRAFTS[stuck].started -= server.STALE_AFTER + 1
    taken = c.post(f"/api/draft/{week}/real_estate").json()
    assert "queued" not in taken and server.DRAFTS[stuck].abandoned
    assert c.get(f"/api/draft/{stuck}").json()["state"] == "failed"
    gate.set()                                                               # the stuck one finishes late: nothing is saved
    time.sleep(0.5)
    assert saved == [] and c.get(f"/api/draft/{stuck}").json()["state"] == "failed"


def test_the_fixed_income_workbook_is_asked_for_first(client):
    _, c = client
    asks = c.get(f"/api/asks/{friday()}/fixed_income").json()
    first = asks["asks"][0]
    assert first["key"] == "fi_workbook" and first["kind"] == "upload" and first["required"] is False
    assert all(a.get("key") != "fi_workbook" for a in asks["optional"])


def test_a_sections_conversations_are_kept_and_listed(client):
    _, c = client
    ok = c.post("/api/history/equities/abcd1234efgh", json={"week_label": "4 Dec 2026", "started": "2026-12-09T08:00:00Z", "html": "<li>hello</li>"})
    assert ok.json() == {"ok": True}
    c.post("/api/history/equities/abcd1234efgh", json={"week_label": "4 Dec 2026", "started": "2026-12-09T08:00:00Z", "html": "<li>hello again</li>"})
    c.post("/api/history/fixed_income/zzzz9999yyyy", json={"html": "<li>other</li>"})
    rows = c.get("/api/history/equities").json()["conversations"]
    assert [r["html"] for r in rows] == ["<li>hello again</li>"]
    assert c.get("/api/history/equities?exclude=abcd1234efgh").json()["conversations"] == []
    assert c.post("/api/history/equities/NOT VALID", json={"html": "x"}).status_code == 422
    assert c.get("/api/history/summary").json()["detail"]["card"]["title"] == "I don't draft that section"


@pytest.mark.skipif(not shutil.which("node"), reason="needs node to run the page's own function")
def test_a_section_left_and_reopened_the_same_day_is_the_same_chat():
    js = (Path(__file__).resolve().parent / "static" / "app.js").read_text(encoding="utf-8")
    split = re.search(r"^function splitChats.*?^}", js, re.S | re.M).group(0)
    script = split + """
    const at = (d, h, m) => new Date(2026, 11, d, h, m).toISOString(), now = new Date(2026, 11, 22, 9, 2);
    const chats = [{ id: "yesterday", week_label: "18 Dec 2026", started: at(21, 9, 1) }, { id: "other week", week_label: "11 Dec 2026", started: at(22, 9, 0) },
                   { id: "undated", week_label: "18 Dec 2026", started: "" }, { id: "just now", week_label: "18 Dec 2026", started: at(22, 9, 1) }];
    const ids = (fresh) => { const r = splitChats(chats, "18 Dec 2026", fresh, now); return [r.earlier.map((c) => c.id), r.today.map((c) => c.id)]; };
    console.log(JSON.stringify([ids(null), ids(at(22, 9, 2))]));"""
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True).stdout
    switched, new_chat = json.loads(out)
    assert switched == [["yesterday", "other week", "undated"], ["just now"]]
    assert new_chat == [["yesterday", "other week", "undated", "just now"], []]


@pytest.mark.skipif(not shutil.which("node"), reason="needs node to run the page's own function")
def test_a_slow_call_says_what_it_is_doing_and_a_quick_one_says_nothing():
    js = (Path(__file__).resolve().parent / "static" / "app.js").read_text(encoding="utf-8")
    page = (re.search(r"^const WAITS = .*?^\];", js, re.S | re.M).group(0) + "\n" + re.search(r"^const waitText = .*?;$", js, re.M).group(0)
            + re.search(r"^function announce.*?^}", js, re.S | re.M).group(0))
    script = page + """
    let convo = 1, seen = [];
    const current = () => { const n = convo; return () => n === convo; };
    const $ = (sel) => ({ hidden: false, append: (line) => seen.push(line) });
    const working = (text) => ({ line: text, stop: () => { seen = seen.filter((x) => x !== text); } });
    const wait = (ms) => new Promise((r) => setTimeout(r, ms)), out = {};
    (async () => {
      announce("/api/hello")(); await wait(500); out.quick = [...seen];
      for (const s of ["fixed_income", "equities", "real_estate", "digital_payments", "focus"]) {
        const done = [announce(`/api/last/2026-12-25/${s}`)]; await wait(500); out[s] = [...seen]; done[0](); out[s].push(seen.length);
      }
      const left = announce("/api/mmf/2026-12-22/generate", "POST"); convo++; await wait(500); out.left = [...seen]; left();
      out.unnamed = waitText("/api/something-new"); out.ranking = waitText("/api/mmf/2026-12-22/generate", "POST");
      console.log(JSON.stringify(out));
    })();"""
    got = json.loads(subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True).stdout)
    assert got.pop("quick") == [] and got.pop("left") == []   # nothing flashes, and nothing follows the analyst to another chat
    assert (got.pop("unnamed"), got.pop("ranking")) == ("Working", "Making the ranking")
    assert len(got) == 5 and all(v == ["Checking where this was left", 0] for v in got.values())


def test_answers_are_understood_in_plain_sentences():
    import answers as a

    assert a.says("Please leave it out", "skip") and a.says("yeah, add it", "add") and not a.says("add it", "skip")
    assert a.says("ndovu is not in today's paper", "absent") and a.says("none are in today's paper", "all")
    assert a.says("remove from this ranking", "absent") and not a.says("remove from this ranking", "all") and a.says("remove all", "all")
    assert a.number("ndovu's rate is 10.47%") == "10.47" and a.number("none") is None
    assert a.after_same("same as AA Kenya Shillings Fund") == "aa kenya shillings fund"
    assert a.after_same("it's absa money market fund usd") == "absa money market fund usd" and a.after_same("add") is None


def test_a_fund_the_list_knows_by_another_spelling_is_suggested():
    import mmf

    listed = ["Cytonn Money Market Fund", "AA Kenya Shillings Fund", "Absa Money Market Fund USD"]
    assert mmf.likely_match("African Alliance Kenya Money Market Fund", listed) == "AA Kenya Shillings Fund"
    assert mmf.likely_match("Absa Dollar MMF", listed) == "Absa Money Market Fund USD"
    assert mmf.likely_match("Zzyx Money Market Fund", listed) is None


def test_mmf_agent_asks_one_gap_at_a_time_until_ready(client):
    import json

    import mmf
    from cytonn_weekly.common import atomic
    from cytonn_weekly.weekly import fund_snip

    _, c = client
    day = "2026-12-16"
    assert c.get(f"/api/mmf/{day}").json()["next"]["kind"] == "snip"
    assert c.put(f"/api/mmf/{day}/snip?source=Daily%20Nation", content=b"not an image").status_code == 422
    seen = c.put(f"/api/mmf/{day}/snip?source=Daily%20Nation", content=b"\x89PNG\r\n\x1a\n" + b"0" * 20).json()
    assert seen["next"]["kind"] == "read" and seen["source"] == "Daily Nation"
    folder = mmf.ROOT.parent / "mmf_daily" / day
    sha = json.loads((folder / "snip.json").read_text())["sha256"]
    listed = fund_snip.DEFAULT_INCLUDE[0]
    rows = [{"id": 0, "name": listed, "currency": "KES", "rate": None}, {"id": 1, "name": "Zzyx Money Market Fund", "currency": "KES", "rate": "10.10"}]
    atomic.write_atomic(folder / f"{sha}.read.json", json.dumps(rows))

    ask = c.get(f"/api/mmf/{day}").json()["next"]
    assert (ask["kind"], ask["missing"]) == ("cell", "rate")
    bad = c.post(f"/api/mmf/{day}/answer", json={"kind": "cell", "value": "500"})
    assert bad.status_code == 422 and "rate" in bad.json()["detail"]["card"]["why"].lower()
    assert c.post(f"/api/mmf/{day}/answer", json={"kind": "snip", "value": "x"}).status_code == 409
    ask = c.post(f"/api/mmf/{day}/answer", json={"kind": "cell", "value": "it is 11.2%"}).json()["next"]
    assert (ask["kind"], ask["name"], ask["maybe"]) == ("new_fund", "Zzyx Money Market Fund", None)
    assert c.post(f"/api/mmf/{day}/answer", json={"kind": "new_fund", "value": "maybe"}).status_code == 422
    ask = c.post(f"/api/mmf/{day}/answer", json={"kind": "new_fund", "value": "please leave it out"}).json()["next"]
    assert ask["kind"] == "missing_rate" and ask["left"] > 1 and len(ask["funds"]) == ask["left"]
    assert c.post(f"/api/mmf/{day}/add", json={"fund": "Handmade Money Market Fund", "currency": "XYZ", "rate": "9"}).status_code == 422
    added = c.post(f"/api/mmf/{day}/add", json={"fund": "Handmade Money Market Fund", "currency": "KES", "rate": "9.5%"})
    assert added.status_code == 200 and added.json()["kes"] >= 1
    first = ask["fund"]
    todo = c.get(f"/api/mmf/{day}").json()["todo"]
    assert [i["kind"] for i in todo] == ["missing_rate"] * len(todo) and len({i["id"] for i in todo}) == len(todo)
    batch = c.post(f"/api/mmf/{day}/fix", json={"items": [{"id": todo[0]["id"], "value": "12.5"}, {"id": todo[1]["id"], "value": "not a rate"}, {"id": "nope", "value": "1"}]}).json()
    assert list(batch["errors"]) == [todo[1]["id"]] and len(batch["view"]["todo"]) == len(todo) - 1
    ask = batch["view"]["next"]
    first = ask["fund"]
    unknown = c.post(f"/api/mmf/{day}/answer", json={"kind": "missing_rate", "value": "qwertyuiop is 10.47"})
    assert unknown.status_code == 422
    ask = c.post(f"/api/mmf/{day}/answer", json={"kind": "missing_rate", "value": f"{first.split()[0].lower()}'s rate is 10.47"}).json()["next"]
    assert ask["kind"] == "missing_rate" and ask["left"] > 1 and first not in ask["funds"][0]
    ask = c.post(f"/api/mmf/{day}/answer", json={"kind": "missing_rate", "value": "remove all"}).json()["next"]
    assert ask["kind"] == "ready"
    assert c.get(f"/api/mmf/{day}/pdf").status_code == 404
    assert c.get(f"/api/mmf/{day}/preview.png").status_code == 404
    made = c.post(f"/api/mmf/{day}/generate")
    assert made.status_code == 200, made.text
    assert c.get(f"/api/mmf/{day}/preview.png").content.startswith(b"\x89PNG")
    assert c.get(f"/api/mmf/{day}/pdf").headers["content-disposition"].startswith("attachment")
    listed = [f for f in c.get("/api/downloads").json()["files"] if f["title"] == "MMF ranking"]
    assert [f["id"] for f in listed] == [f"mmf-{day}"]
    assert c.get(f"/api/downloads/mmf-{day}").content.startswith(b"%PDF")
    assert c.get("/api/downloads/mmf-2001-01-01").status_code == 404


def test_cbk_page_checks_on_request_keeps_history_and_the_watch_is_off(client, monkeypatch):
    import time

    import mmf
    import notices

    _, c = client
    assert not notices.watching()
    page = c.get("/api/notice/tbill").json()
    assert page["check"] is None and page["history"] == [] and page["watching"] is False
    assert c.get("/api/notice/nonsense").status_code == 404
    assert c.post("/api/notice/tbill/check?day=soon").status_code == 422

    def fake(day, folder, fetchers, progress):
        with progress.step("Looking up CBK"):
            pass
        return {"day": day.isoformat(), "notices": [{"value_date": "2026-12-14"}], "warnings": []}

    module = notices.notice_store.MODULES["tbill"]
    monkeypatch.setattr(module, "build_notices", fake)
    monkeypatch.setattr(module, "write_docx", lambda notice: b"docx")
    job = c.post("/api/notice/tbill/check?day=2026-12-10").json()["id"]
    for _ in range(100):
        state = c.get(f"/api/notice-job/{job}").json()
        if state["status"] != "running":
            break
        time.sleep(0.05)
    assert state["status"] == "done" and state["found"] == ["2026-12-14"]
    page = c.get("/api/notice/tbill").json()
    assert page["check"]["state"] == "found" and page["history"][0]["emailed_at"] is None
    assert c.get("/api/notice/tbill/2026-12-14.docx").content == b"docx"
    assert c.get("/api/notice/tbill/2026-12-07.docx").status_code == 404
    assert (mmf.ROOT.parent / "notices").is_dir()   # the shared folder, here a temporary one


def test_focus_asks_for_the_topic_then_keeps_it(client):
    _, c = client
    week = c.get("/api/hello").json()["weeks"][0]["value"]
    assert c.get(f"/api/asks/{week}/focus").json()["asks"][0]["kind"] == "topic"
    assert c.post(f"/api/focus/{week}", json={"text": "  "}).status_code == 422
    got = c.post(f"/api/focus/{week}", json={"text": "Affordable housing: Overview; Supply; Conclusion"}).json()
    assert got["asks"] == [] and got["in_place"] == ["Topic: Affordable housing"]
    parts = c.get(f"/api/sources/{week}/focus").json()
    assert [p["sources"] for p in parts["pieces"]] == [0] * len(parts["pieces"])
    assert c.post(f"/api/sources/{week}/focus", json={"subject": "nothing", "url": "https://example.com"}).status_code == 422


def test_review_is_walked_and_only_then_approved(client):
    server, c = client
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend" / "tests"))
    from review_helpers import make_review
    from cytonn_weekly.review import store as review_store

    week = c.get("/api/hello").json()["weeks"][0]["value"]
    url = f"/api/review/{week}/digital_payments"
    assert c.get(url).status_code == 404
    review = make_review(tamper=True)
    review.report_type, review.period = "weekly", server.period_of(server.week_of(week))
    review_store.save_review(review, section="digital_payments", db_path=server.DB)
    got = c.get(url).json()
    assert got["flagged"] and got["decision"] is None
    stale = c.post(url + "/item", json={"run_id": got["run_id"] + 1, "index": 0, "action": "keep"})
    assert stale.status_code == 409
    first = got["flagged"][0]
    after = c.post(url + "/item", json={"run_id": got["run_id"], "index": first["index"], "action": "fix", "text": "wrong price"}).json()
    assert after["flagged"][0]["resolution"] == "fix_needed"
    unseen = c.post(url + "/decide", json={"run_id": after["run_id"], "decision": "approved", "flagged": 0})
    assert unseen.status_code == 409
    done = c.post(url + "/decide", json={"run_id": after["run_id"], "decision": "approved", "flagged": len(after["flagged"])}).json()
    assert done["decision"] == "approved"
    assert c.post(url + "/decide", json={"run_id": done["run_id"], "decision": "rejected"}).status_code == 409


def test_sign_in_gates_the_api_and_roles_hold(client, tmp_path, monkeypatch):
    server, _ = client
    import accounts
    import mmf
    from fastapi.testclient import TestClient

    monkeypatch.setattr(mmf, "MAIN_DATA", tmp_path / "main")
    monkeypatch.setenv("CYTONN_JWT_SECRET", "test-secret-test-secret-test-secret")
    monkeypatch.setattr(accounts.getpass, "getpass", lambda prompt: "a-long-password")
    accounts.make_admin("boss@example.com", "Boss")
    c = TestClient(server.create_app())
    try:
        assert c.get("/api/hello").status_code == 401
        assert c.get("/api/session").json()["user"] is None
        assert c.post("/api/auth/login", json={"email": "boss@example.com", "password": "wrong-password"}).status_code == 401
        assert c.post("/api/auth/login", json={"email": "boss@example.com", "password": "a-long-password"}).status_code == 200
        assert c.get("/api/session").json()["user"]["role"] == "admin"
        assert c.get("/api/hello").status_code == 200
        made = c.post("/api/auth/users", json={"email": "r@example.com", "name": "R", "role": "reviewer"})
        assert made.status_code == 201
        accounts.make_admin("r@example.com", "R")
        conn = accounts.database.open_db(accounts.users_db())
        with conn.transaction():
            conn.execute("UPDATE users SET role = 'reviewer' WHERE email = 'r@example.com'")
        conn.close()
        c.post("/api/auth/login", json={"email": "r@example.com", "password": "a-long-password"})
        assert c.get("/api/plan/2026-12-11").status_code == 403
        assert c.get("/api/assignments").status_code == 200
        assert c.get("/api/downloads").status_code == 200   # read only for a reviewer
        assert c.get("/api/auth/users").status_code == 403
    finally:
        monkeypatch.delenv("CYTONN_REQUIRE_AUTH", raising=False)


def test_a_pasted_list_of_focus_titles_is_taken_past_eight(client):
    server, c = client
    banks = "\n".join(f"{n}. Bank {n} Earnings Note" for n in range(1, 12))
    assert server.topic_and_titles("Banks Report\n" + banks) == server.topic_and_titles("Banks Report: " + "; ".join(f"Bank {n} Earnings Note" for n in range(1, 12)) + ";")
    week = c.get("/api/hello").json()["weeks"][0]["value"]
    assert c.post(f"/api/focus/{week}", json={"text": "Banks Report\n" + banks}).status_code == 200
    assert len(c.get(f"/api/sources/{week}/focus").json()["pieces"]) >= 11


def test_a_focus_draft_is_given_its_topic_and_titles(client, monkeypatch):
    server, c = client
    week = c.get("/api/hello").json()["weeks"][0]["value"]
    c.post(f"/api/focus/{week}", json={"text": "Banks: KCB; Equity"})
    seen = []

    class Spec:
        def build(self, ctx):
            seen.append(ctx)
            raise RuntimeError("stop here")

    monkeypatch.setattr(server.report_sections, "spec_for", lambda *a: Spec())
    server.BUSY.acquire()
    d = server.Draft("x", "focus", server.week_of(week))
    server.work(d)
    assert (seen[0].topic, seen[0].sections) == ("Banks", ("KCB", "Equity")) and d.state == "failed"


def test_coming_back_to_a_section_finds_the_running_or_stopped_draft(client):
    server, c = client
    week = c.get("/api/hello").json()["weeks"][0]["value"]
    assert c.get(f"/api/last/{week}/focus").json() == {"started": False}
    d = server.Draft("running1", "focus", server.week_of(week))
    server.DRAFTS[d.id] = d
    try:
        assert c.get(f"/api/last/{week}/focus").json() == {"id": "running1"}
        assert c.get(f"/api/last/{week}/equities").json() == {"started": False}
        d.state, d.error = "failed", {"title": "stopped"}
        assert c.get(f"/api/last/{week}/focus").json() == {"error": {"title": "stopped"}}
    finally:
        del server.DRAFTS[d.id]


def test_each_downloaded_word_file_is_listed_and_kept_as_it_was(client, monkeypatch, tmp_path):
    server, c = client
    week = c.get("/api/hello").json()["weeks"][0]["value"]
    out = tmp_path / "Equities.docx"
    monkeypatch.setattr(server.weekly_export, "write_weekly_report", lambda *a, **k: out)
    for text in (b"first", b"second"):
        out.write_bytes(text)
        assert c.get(f"/api/download/{week}/equities").content == text
    files = c.get("/api/downloads").json()["files"]
    assert [(f["title"], f["week"], f["name"]) for f in files] == [("Equities", week, "Equities.docx")] * 2
    assert [f["drafted_by"] for f in files] == [""] * 2   # no sign-in here, so no name to give
    with server._HISTORY_LOCK, server._history_db() as con:
        con.execute("INSERT INTO drafters VALUES ('equities', ?, 'Jane Doe')", (week,))
    c.get(f"/api/download/{week}/equities")
    assert c.get("/api/downloads").json()["files"][0]["drafted_by"] == "Jane Doe"
    assert [c.get(f"/api/downloads/{f['id']}").content for f in files] == [b"second", b"first"]
    assert c.get("/api/downloads/nothing").status_code == 404


def test_the_chat_starts_on_the_week_assignments_are_for(client):
    server, c = client
    first = c.get("/api/hello").json()["weeks"][0]["value"]
    assert first == server.assignment_friday().isoformat()
    assert c.get(f"/api/plan/{first}").status_code == 200
    assert c.get(f"/api/plan/{server.assignment_friday() + timedelta(weeks=1)}").status_code == 422


def test_the_snip_s_date_is_offered_and_never_taken_as_today(client, monkeypatch):
    import mmf

    _, c = client
    monkeypatch.setattr(mmf.mmf_daily, "printed_day", lambda data: date(2026, 12, 17))
    assert c.post("/api/mmf-date", content=b"x").json() == {"day": "2026-12-17", "label": "Thursday 17 December 2026"}
    monkeypatch.setattr(mmf.mmf_daily, "printed_day", lambda data: None)
    assert c.post("/api/mmf-date", content=b"x").json() == {"day": None, "label": None}


def test_a_rate_already_given_can_be_changed(client):
    import json

    import mmf
    from cytonn_weekly.common import atomic
    from cytonn_weekly.weekly import fund_snip

    _, c = client
    day = "2026-12-16"
    c.put(f"/api/mmf/{day}/snip?source=Daily%20Nation", content=b"\x89PNG\r\n\x1a\n" + b"0" * 20)
    folder = mmf.ROOT.parent / "mmf_daily" / day
    sha = json.loads((folder / "snip.json").read_text())["sha256"]
    listed = fund_snip.DEFAULT_INCLUDE[0]
    atomic.write_atomic(folder / f"{sha}.read.json", json.dumps([{"id": 0, "name": listed, "currency": "KES", "rate": "10.10"}]))

    def edit(query, value=""):
        return c.post(f"/api/mmf/{day}/edit", json={"query": query, "value": value})

    assert edit(listed).json() == {"funds": [{"fund": listed, "currency": "KES", "rate": "10.10", "row": 0}], "view": None}
    assert edit(listed, "500").status_code == 422
    assert edit("no such fund", "9").json() == {"funds": [], "view": None}
    other_day = "2026-12-04"   # an earlier day's paper is kept under its own day
    c.put(f"/api/mmf/{other_day}/snip?source=Daily%20Nation", content=b"\x89PNG\r\n\x1a\n" + b"0" * 20)
    assert c.get(f"/api/mmf/{other_day}").json()["next"]["kind"] == "read"
    assert edit(listed, "11.5%").json()["view"] and edit(listed).json()["funds"][0]["rate"] == "11.5"
    other = c.get(f"/api/mmf/{day}").json()["next"]["fund"]   # a fund typed because the paper lacks it can be changed too
    c.post(f"/api/mmf/{day}/answer", json={"kind": "missing_rate", "value": "9"})
    assert edit(f"{other} kes", "9.5").json()["view"]
    assert [f["rate"] for f in edit(f"{other} kes").json()["funds"]] == ["9.5"]


def test_each_section_says_who_has_it_this_week(client, tmp_path, monkeypatch):
    from datetime import timedelta

    import accounts
    import mmf
    from fastapi.testclient import TestClient

    server, _ = client
    monkeypatch.setattr(mmf, "MAIN_DATA", tmp_path / "main")
    monkeypatch.setenv("CYTONN_JWT_SECRET", "test-secret-test-secret-test-secret")
    monkeypatch.setattr(accounts.getpass, "getpass", lambda prompt: "a-long-password")
    accounts.make_admin("jane@example.com", "Jane Doe")
    accounts.make_admin("sam@example.com", "Sam")
    accounts.auto_store.set_assignments({"fixed_income": "jane@example.com", "digital_payments": "sam@example.com"}, accounts.users_db())
    c = TestClient(server.create_app())
    c.post("/api/auth/login", json={"email": "jane@example.com", "password": "a-long-password"})
    friday = server.assignment_friday()

    def held(week):
        return {s["slug"]: (s.get("who"), s.get("mine")) for s in c.get(f"/api/plan/{week}").json()["sections"]}

    now = held(friday)
    assert now["fixed_income"] == ("Jane", True) and now["digital_payments"] == ("Sam", False) and now["equities"] == (None, None)
    assert set(held(friday - timedelta(weeks=1)).values()) == {(None, None)}


def test_charts_the_tool_cannot_draw_are_asked_for(client):
    _, c = client
    week = "2026-12-11"

    def states(section):
        return {x["key"]: x["state"] for x in c.get(f"/api/charts/{week}/{section}").json()["charts"]}

    assert states("equities") == {"nasi_pe": "needed", "nasi_yield": "needed"}
    assert set(states("fixed_income").values()) == {"needed"} and states("digital_payments") == {}
    assert c.put(f"/api/charts/{week}/nasi_pe", content=b"not an image").status_code == 422
    assert c.put(f"/api/charts/{week}/nope", content=b"x").status_code == 404
    assert c.put(f"/api/charts/{week}/nasi_pe", content=b"\x89PNG\r\n\x1a\n" + b"0" * 20).status_code == 200
    assert states("equities")["nasi_pe"] == "uploaded"


def test_automatic_work_asks_for_files_and_tells_the_analyst_when_the_digital_payments_draft_fails(client, tmp_path, monkeypatch):
    from datetime import datetime

    import accounts
    import auto
    import mmf
    from api.scheduler import NAIROBI_TZ
    from fastapi.testclient import TestClient

    server, c = client
    monkeypatch.setattr(mmf, "MAIN_DATA", tmp_path / "main")
    monkeypatch.setattr(accounts.getpass, "getpass", lambda prompt: "a-long-password")
    monkeypatch.delenv("CYTONN_INGEST_EMAIL", raising=False)
    accounts.make_admin("a@example.com", "A")
    accounts.auto_store.set_assignments({"fixed_income": "a@example.com"}, accounts.users_db())
    out = []
    send = lambda to, subject, body, attachments=(), **_: out.append((to, subject)) or True
    scheduler = auto.build(server, send)

    scheduler.tick(now=datetime(2026, 12, 11, 18, 30, tzinfo=NAIROBI_TZ))   # Friday evening: ask for the files
    assert [to for to, _ in out if to == ["a@example.com"]], out

    def failing(d):
        d.state, d.error = "failed", {"title": "no"}
        server.BUSY.release()

    monkeypatch.setattr(server, "work", failing)
    monkeypatch.setenv("CYTONN_AUTO_MAX_RETRIES", "1")
    monkeypatch.setenv("CYTONN_LLM_PROVIDER", "local")   # the faked worker never reaches a model
    monkeypatch.setenv("EXA_API_KEY", "test-key")
    out.clear()
    scheduler.tick(now=datetime(2026, 12, 12, 9, 0, tzinfo=NAIROBI_TZ), force=True)
    assert any("digital payments" in subject.lower() and "failed" in subject.lower() for _, subject in out), out
    assert not any("failed" in subject.lower() and "digital payments" not in subject.lower() for _, subject in out), out
    assert server.BUSY.acquire(blocking=False)   # the slot was given back
    server.BUSY.release()

    # links made for the old pages still land somewhere
    for old, new in (("/tbill-notice", "/?section=tbill"), ("/overview", "/"), ("/reviews/999999", "/")):
        assert c.get(old, follow_redirects=False).headers["location"] == new


def test_sharing_the_main_accounts_means_the_hosted_database(monkeypatch):
    import accounts

    assert accounts.users_db() is not None   # on this machine: a local file, never the hosted database
    monkeypatch.setenv("CYTONN_AGENTIC_SHARED_DB", "1")
    assert accounts.users_db() is None       # None is how the engine says "the configured database"


def test_an_automatic_draft_that_works_emails_once_and_is_not_drafted_again(client, tmp_path, monkeypatch):
    from datetime import datetime

    import accounts
    import auto
    import mmf
    from api.scheduler import NAIROBI_TZ

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend" / "tests"))
    from review_helpers import make_review

    server, _ = client
    monkeypatch.setattr(mmf, "MAIN_DATA", tmp_path / "main")
    monkeypatch.setattr(accounts.getpass, "getpass", lambda prompt: "a-long-password")
    monkeypatch.delenv("CYTONN_INGEST_EMAIL", raising=False)
    monkeypatch.setenv("CYTONN_LLM_PROVIDER", "local")
    monkeypatch.setenv("EXA_API_KEY", "test-key")
    accounts.make_admin("a@example.com", "A")
    accounts.auto_store.set_assignments({"digital_payments": "a@example.com"}, accounts.users_db())
    out, drafted = [], []
    scheduler = auto.build(server, lambda to, subject, body, attachments=(), **_: out.append(subject) or True)

    def works(d):
        review = make_review()
        review.report_type, review.period = "weekly", server.period_of(d.week)
        server.review_store.save_review(review, section=d.section, db_path=server.DB)
        d.state = "done"
        drafted.append(d.section)
        server.BUSY.release()

    monkeypatch.setattr(server, "work", works)
    for hour in (9, 10, 11):
        scheduler.tick(now=datetime(2026, 12, 12, hour, 0, tzinfo=NAIROBI_TZ), force=True)
    assert drafted == ["digital_payments"]   # three looks, one draft, and no other section
    assert len([s for s in out if "Ready for Review: Digital Payments" in s]) == 1


def test_the_result_carries_what_the_draft_noticed(client):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend" / "tests"))
    from review_helpers import make_review

    server, _ = client
    review = make_review()
    review.section["warnings"] = ["only 0 of 4 highlights found for 2026-12-04 to 2026-12-11", {"not": "text"}]
    assert [m["why"] for m in server.summarize(review)["groups"]["look"] if not m["ref"]] == ["only 0 of 4 highlights found for 4 Dec 2026 to 11 Dec 2026"]


@pytest.mark.parametrize("section", ["fixed_income", "equities", "real_estate", "digital_payments", "focus"])
def test_every_section_sorts_its_messages_by_how_soon_they_need_the_analyst(client, section):
    from cytonn_weekly.review.figures import Flag
    from cytonn_weekly.review.model import CoordinatorReview, ReviewItem

    server, c = client
    day = friday()

    def item(ref, kind, message="m", sources=(), item_kind="table_row"):
        return ReviewItem(kind=item_kind, ref=ref, status="flagged", detail=[Flag(kind, "table", ref, None, message, sources=list(sources))])

    def two(a, b):
        return [{"source": "CBK", "normalized": a}, {"source": "the workbook", "normalized": b}]

    items = [item("chart: points of the series", "series_defect"), item("chart: average", "series_defect"),
             item("log", "sources_disagree", sources=two("31874.15", "31874.00")),
             item("rate", "sources_disagree", "sources give different figures", two("8.7545", "8.7585")),
             item("typed", "unsourced"), item("outlook", "carried_forward"), item("figure", "mismatch"), item("row", "missing"),
             item("range (not available yet)", "not_implemented", item_kind="unavailable_part"), item("chart: not drawn", "stale")]
    warnings = ["Land: not searched (4 higher-priority pieces already drafted)", "something new the engine says",
                "interbank: typed as 8.7545%, but the uploaded workbook has 8.7585% (C1). The typed value is used.",
                "remittances: typed as 426.13337, but the uploaded workbook has 426.12469 (G18). The typed value is used.",
                "placements: typed as 12%, but the uploaded workbook has 9% (C6). The typed value is used."]
    blocks = [{"id": "r", "kind": "unavailable", "title": "range", "reason": "none was given"},
              {"id": "s", "kind": "supplied", "title": "typed text", "body_md": "As at 18th December. redraft"}, {"id": "n", "kind": "narrative", "headline": "A headline."}]
    review = CoordinatorReview(section={"section": section, "blocks": blocks, "warnings": warnings}, review_items=items)
    review.period = server.period_of(server.week_of(day))
    refs = lambda name: [m["ref"] or m["why"].split(":")[0] for m in server.triage.groups(review)[name]]
    assert refs("fix") == ["outlook", "figure", "row", "chart: not drawn", "range: not written", "typed text"]
    assert refs("look") == ["chart: average", "rate", "typed", "Pieces the model wrote (1)", "something new the engine says", "placements"]   # an unknown note is never called routine
    assert refs("info") == ["chart: points of the series", "log", "Land", "interbank", "remittances"]

    items[5].resolve("accept")
    assert "outlook" in refs("info") and "outlook" not in refs("fix")   # answered, so it no longer waits
    server.review_store.save_review(review, section=section, db_path=server.DB)
    got = c.get(f"/api/review/{day}/{section}").json()
    assert [m["ref"] or m["why"].split(":")[0] for m in got["also"]] == ["typed text", "Pieces the model wrote (1)", "something new the engine says", "placements"]
    levels = [i["level"] for i in got["flagged"]]
    assert levels == sorted(levels, key=["fix", "look", "info"].index) and len(levels) == len(items)   # the review starts with what to fix


def test_a_chat_command_left_at_the_end_of_typed_text_is_not_printed(client):
    from wording import without_command

    server, c = client
    text = "The range is 12.6%-12.8%, guided by the curve as at 18th December 2026."
    got = c.post(f"/api/form/{friday()}", json={"notes": {"bidding_range": text + " redraft"}}).json()
    assert got["left_out"] == "redraft"
    assert server.weekly_inputs.read_notes(server.week_of(friday()), server.ROOT)["bidding_range"] == text
    assert without_command("12.6%-12.8% Draft it.") == ("12.6%-12.8%", "Draft it")
    for fine in (text, "Investors should keep", "Rates are under review", "redraft"):
        assert without_command(fine) == (fine, "")


@pytest.mark.parametrize("provider, searched", [("bedrock", True), ("local", False)])
def test_a_bedrock_draft_looks_for_sources_first_in_every_section(client, monkeypatch, provider, searched):
    from types import SimpleNamespace

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend" / "tests"))
    from review_helpers import make_review

    server, c = client
    looked: list[str] = []
    monkeypatch.setenv("CYTONN_LLM_PROVIDER", provider)
    monkeypatch.setattr(server.source_gather, "gather", lambda pieces, **kw: looked.append(list(pieces)) or ([], True))
    monkeypatch.setattr(server.report_sections, "spec_for", lambda t, s: SimpleNamespace(build=lambda ctx: make_review()))
    monkeypatch.setattr(server, "setup_problem", lambda: None)
    monkeypatch.setattr(server, "fetch_cbk_tables", lambda *a, **k: [])
    monkeypatch.setattr(server, "fill_chart_history", lambda *a, **k: None)
    for slug in ("fixed_income", "equities", "real_estate", "digital_payments", "focus"):
        looked.clear()
        if (provider, slug) == ("local", "real_estate"):
            continue   # refused before it starts: the local model can't write it
        draft_id = c.post(f"/api/draft/{friday()}/{slug}").json()["id"]
        for _ in range(200):
            state = c.get(f"/api/draft/{draft_id}").json()
            if state["state"] != "drafting":
                break
            time.sleep(0.05)
        assert state["state"] == "done", (slug, state)
        assert len(looked) == (1 if searched else 0), slug


def test_the_analysts_own_calls_are_asked_for_in_fixed_income_only_and_saved_as_notes(client):
    server, c = client
    day = friday()
    keys = lambda s: {a["key"] for got in [c.get(f"/api/asks/{day}/{s}").json()] for a in got["asks"] + got["optional"] if a.get("note")}
    assert keys("fixed_income") == {"bidding_range", "inflation_projection"}
    assert all(not keys(s) for s in ("equities", "real_estate", "digital_payments", "focus"))
    assert c.post(f"/api/form/{day}", json={"notes": {"bidding_range": "12.50% to 12.80%"}}).status_code == 200
    assert keys("fixed_income") == {"inflation_projection"}
    assert c.post(f"/api/form/{day}", json={"notes": {"nonsense": "x"}}).status_code == 422


@pytest.mark.parametrize("section", ["fixed_income", "equities", "real_estate", "digital_payments", "focus"])
def test_a_section_started_is_carried_on_when_come_back_to_and_the_mailbox_is_looked_in(client, monkeypatch, section):
    server, c = client
    day = friday()
    monkeypatch.setattr(server, "fetch_cbk_tables", lambda week: [])
    monkeypatch.setattr(server, "look_ahead", lambda week: None)
    monkeypatch.setattr(server.cbk_bulletin, "fetch_bulletin", lambda ending: (_ for _ in ()).throw(LookupError()))
    monkeypatch.setattr(server.inbox_ingest, "ingest_configured", lambda: True)
    monkeypatch.setattr(server.inbox_ingest, "ingest_week", lambda week, **kw: {"stored": [{}, {}]})
    assert c.get(f"/api/last/{day}/{section}").json() == {"started": False}
    labels = [d["label"] for d in c.post(f"/api/prepare/{day}/{section}").json()["done"]]
    assert "Mailbox checked: 2 files filed for this week" in labels
    assert c.get(f"/api/last/{day}/{section}").json() == {"started": True}


def test_the_cbk_watch_looks_as_often_as_notice_poll_minutes_says(client, monkeypatch):
    import notices
    monkeypatch.setenv("CYTONN_NOTICE_POLL_MINUTES", "5")
    assert notices.every() == 300
    monkeypatch.delenv("CYTONN_NOTICE_POLL_MINUTES")
    assert notices.every() == 15 * 60


@pytest.mark.parametrize("slug,title", [("fixed_income", "Fixed Income"), ("equities", "Equities"), ("real_estate", "Real Estate"),
                                         ("digital_payments", "Digital Payments"), ("focus", "Focus of the Week")])
def test_the_assignment_email_says_the_draft_is_automatic_only_when_it_is(slug, title):
    import accounts
    _, manual = accounts.assigned_mail("Ann", title, "2026-12-18", f"https://x/?section={slug}")
    _, auto = accounts.assigned_mail("Ann", title, "2026-12-18", f"https://x/?section={slug}", automatic=True)
    assert "open the section in the assistant to draft it when ready" in manual and "automatically" not in manual
    assert "generated automatically, and you will" in auto and "draft it when ready" not in auto and f"section={slug}" in auto


def test_only_the_sections_the_scheduler_drafts_are_called_automatic(monkeypatch):
    import accounts
    monkeypatch.setattr(accounts, "auto_enabled", lambda: True)
    monkeypatch.setattr(accounts, "sign_in_on", lambda: True)
    assert [s for s in ("fixed_income", "equities", "real_estate", "digital_payments", "focus") if accounts.drafts_itself(s)] == \
        ["digital_payments"]
    monkeypatch.setattr(accounts, "auto_enabled", lambda: False)
    assert not any(accounts.drafts_itself(s) for s in ("fixed_income", "equities", "real_estate", "digital_payments", "focus"))


@pytest.mark.parametrize("section", ["fixed_income", "equities", "real_estate", "digital_payments", "focus"])
def test_the_approval_keeps_the_name_of_who_decided(client, monkeypatch, section):
    server, c = client
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend" / "tests"))
    from review_helpers import make_review
    import accounts
    from cytonn_weekly.review import store as review_store
    monkeypatch.setattr(accounts, "user_name", lambda request: "Kelvin Kamau")
    week = c.get("/api/hello").json()["weeks"][0]["value"]
    review = make_review()
    review.report_type, review.period = "weekly", server.period_of(server.week_of(week))
    review_store.save_review(review, section=section, db_path=server.DB)
    url = f"/api/review/{week}/{section}"
    assert c.get(url).json()["by"] == ""
    done = c.post(url + "/decide", json={"run_id": review.run_id, "decision": "approved", "flagged": 0}).json()
    assert done["by"] == "Kelvin Kamau" and c.get(url).json()["by"] == "Kelvin Kamau"


def test_every_change_to_a_section_is_behind_the_owner_check():
    """The page asks before changing someone else's section by the route's first word, so every such route must be listed."""
    static = Path(__file__).resolve().parent / "static"
    listed = re.search(r"const CHANGES = .*?\((.*?)\)", (static / "app.js").read_text(encoding="utf-8")).group(1).split("|")
    routes = re.findall(r'@app\.(?:post|put|delete)\("/api/([a-z-]+)', "".join(
        (static.parent / f).read_text(encoding="utf-8") for f in ("server.py", "review_chat.py")))
    assert set(routes) - {"history", "notice"} <= set(listed)


def test_no_test_can_reach_the_real_mail_settings(client):
    server, _ = client
    server.create_app()                                  # loads .env the way the running app does
    from api import notify
    assert notify._smtp_config() is None
    with pytest.raises(OSError):
        smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=5)


def test_a_link_in_real_estate_goes_to_a_sector(client, monkeypatch):
    server, c = client
    week = c.get("/api/hello").json()["weeks"][0]["value"]
    parts = [p["subject"] for p in c.get(f"/api/sources/{week}/real_estate").json()["pieces"]]
    assert parts == list(server.snip_store.LIVE.values())
    seen = []
    monkeypatch.setattr(server.source_store, "fetch_page",
                        lambda url, subject, end: seen.append((url, subject)) or type("S", (), {"meta": lambda self: {"host": "example.com"}})())
    got = c.post(f"/api/sources/{week}/real_estate", json={"url": "https://example.com/a", "subject": "Land"}).json()
    assert got["host"] == "example.com" and seen == [("https://example.com/a", "Land")]


def test_the_activity_log_keeps_changes_and_downloads_and_not_reads(client):
    server, c = client
    week = c.get("/api/hello").json()["weeks"][0]["value"]
    assert c.get("/api/activity").json()["entries"] == []
    c.post(f"/api/focus/{week}", json={"text": "=Rates this year"})
    c.get(f"/api/asks/{week}/focus")
    c.get(f"/api/download/{week}/focus")   # nothing to download yet: refused, so not logged
    c.post(f"/api/form/{week}", json={"fields": {"not_a_field": "1"}})   # refused: not logged
    got = c.get("/api/activity").json()
    assert [(e["action"], e["section"], e["week"], e["detail"]) for e in got["entries"]] == [("Set the Focus topic", "focus", week, "=Rates this year")]
    assert got["weeks"] == [week]
    assert c.get(f"/api/activity?section=equities").json()["entries"] == []
    assert "'=Rates this year" in c.get("/api/activity.csv").text   # never read as a formula
    trail = c.get(f"/api/activity/trail/{week}/focus").json()
    assert len(trail["entries"]) == 1 and trail["flagged"] == [] and trail["decision"] is None


def test_who_is_named_and_only_an_admin_reads_the_log(tmp_path):
    import activity
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    import accounts

    real = accounts.sign_in_on
    accounts.sign_in_on = lambda: True
    try:
        other = FastAPI()
        activity.register(other, lambda: tmp_path / "h.db", lambda: tmp_path / "x.db")
        for url in ("/api/activity", "/api/activity.csv", "/api/activity/trail/2026-12-18/focus"):
            assert TestClient(other).get(url).status_code in (401, 403)
    finally:
        accounts.sign_in_on = real


def test_a_review_change_is_logged_with_the_old_and_new_wording(tmp_path):
    import activity
    from review_helpers import make_review
    from cytonn_weekly.report_types import normalize_period
    from cytonn_weekly.review import store as review_store

    review = make_review()
    index, item = next((i, x) for i, x in enumerate(review.review_items) if (x.context or {}).get("text"))
    review.period = normalize_period("weekly", "2026-12-18")
    review_store.save_review(review, section="digital_payments", db_path=tmp_path / "a.db")
    said = activity.describe("POST", "/api/review/2026-12-18/digital_payments/item", {}, {"index": index, "action": "change", "text": "New wording."}, tmp_path / "a.db")
    assert (said["action"], said["before"], said["after"]) == ("Rewrote text", item.context["text"], "New wording.")


def _late_week(client, monkeypatch):
    """A Saturday past the cutoff with a faked engine: (server, web client, scheduler, drafted sections in order, emails)."""
    import accounts
    import auto

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend" / "tests"))
    from review_helpers import make_review

    server, c = client
    monkeypatch.delenv("CYTONN_INGEST_EMAIL", raising=False)
    monkeypatch.setenv("CYTONN_LLM_PROVIDER", "local")
    monkeypatch.setenv("EXA_API_KEY", "test-key")
    monkeypatch.setattr(server, "fetch_cbk_tables", lambda *a, **k: [])
    monkeypatch.setattr(server, "fill_chart_history", lambda *a, **k: None)
    monkeypatch.setattr(accounts, "users_db", lambda: server.DB)
    monkeypatch.setattr(accounts.getpass, "getpass", lambda prompt: "a-long-password")
    accounts.make_admin("a@example.com", "A")
    drafted, out = [], []

    def build(ctx):
        drafted.append(ctx.section)
        return make_review(tamper=False)

    class Spec:
        def __init__(self, slug):
            self.slug = slug

        def build(self, ctx):
            object.__setattr__(ctx, "section", self.slug)
            return build(ctx)

    monkeypatch.setattr(server.report_sections, "spec_for", lambda report_type, slug, *a: Spec(slug))
    scheduler = auto.build(server, lambda to, subject, body, attachments=(), **_: out.append(subject) or True)
    return server, c, scheduler, drafted, out


def _file_in(server, monkeypatch, slug, sha="a" * 64):
    """A file the analysts sent for a section, as the store records it (its contents are never opened here)."""
    import json

    from cytonn_weekly.common import atomic

    week = server.week_of("2026-12-11")
    if slug == "real_estate":
        snip = {"hash": sha, "sector": "land", "confirmed": True, "filename": "a.png"}
        monkeypatch.setattr(server.snip_store, "list_snips", lambda week_end, root=None: [snip])
        return "Real Estate snips"
    slot = {"fixed_income": "fi_workbook", "equities": "equities_workbook", "digital_payments": "dp_workbook"}[slug]
    folder = server.weekly_inputs.week_dir(week, server.ROOT)
    folder.mkdir(parents=True, exist_ok=True)
    manifest = server.weekly_inputs.read_manifest(week, server.ROOT)
    manifest[f"{slot}.xlsx"] = {"slot": slot, "stored_name": f"{slot}.xlsx", "sha256": sha, "matches": True, "fetched_from": None}
    atomic.write_atomic(folder / "manifest.json", json.dumps(manifest))
    return server.weekly_inputs.BY_SLUG[slot].title


@pytest.mark.parametrize("slug", ["fixed_income", "equities", "real_estate", "digital_payments"])
def test_a_late_file_redrafts_only_the_section_that_drafts_itself(client, monkeypatch, slug):
    from datetime import datetime

    from api.scheduler import NAIROBI_TZ

    server, c, scheduler, drafted, out = _late_week(client, monkeypatch)
    monkeypatch.setattr(server.snip_store, "list_snips", lambda week_end, root=None: [])
    at = lambda hour: datetime(2026, 12, 12, hour, 0, tzinfo=NAIROBI_TZ)
    scheduler.tick(now=at(8))
    scheduler.tick(now=at(9))
    assert drafted == ["digital_payments"]
    if slug != "digital_payments":   # the analyst drafted it
        server.work(_seated(server, slug))
    last = c.get(f"/api/last/2026-12-11/{slug}").json()["result"]
    assert last["late"] == [] and last["automatic"] == (slug == "digital_payments")

    name = _file_in(server, monkeypatch, slug)
    assert c.get(f"/api/last/2026-12-11/{slug}").json()["result"]["late"] == [name]   # every section says so
    drafted.clear()
    for hour in (10, 11):
        scheduler.tick(now=at(hour))
    assert drafted == (["digital_payments"] if slug == "digital_payments" else [])
    assert len([s for s in out if "Ready for Review" in s]) == (2 if slug == "digital_payments" else 1)


def _seated(server, slug, by="Ann"):
    """A draft an analyst started, holding a seat as the app gives it one."""
    server.BUSY.acquire()
    d = server.Draft(id=f"{slug}-1", section=slug, week=server.week_of("2026-12-11"), by=by)
    server.DRAFTS[d.id] = d
    return d


def test_a_section_drafted_by_hand_is_not_drafted_automatically_that_week(client, monkeypatch):
    from datetime import datetime

    from api.scheduler import NAIROBI_TZ

    server, c, scheduler, drafted, out = _late_week(client, monkeypatch)
    server.work(_seated(server, "digital_payments"))
    drafted.clear()
    scheduler.tick(now=datetime(2026, 12, 12, 9, 0, tzinfo=NAIROBI_TZ))
    assert drafted == [] and not [s for s in out if "Ready for Review" in s]


def test_the_plan_says_which_section_drafts_itself_and_who_is_emailed(client, monkeypatch, tmp_path):
    from datetime import datetime

    import accounts
    import mmf
    from fastapi.testclient import TestClient

    server, _ = client
    monkeypatch.setattr(mmf, "MAIN_DATA", tmp_path / "main")
    monkeypatch.setenv("CYTONN_JWT_SECRET", "test-secret-test-secret-test-secret")
    monkeypatch.setattr(accounts.getpass, "getpass", lambda prompt: "a-long-password")
    accounts.make_admin("jane@example.com", "Jane Doe")
    accounts.make_admin("sam@example.com", "Sam")
    c = TestClient(server.create_app())
    c.post("/api/auth/login", json={"email": "jane@example.com", "password": "a-long-password"})
    week = server.assignment_friday()

    class Clock(datetime):
        at = datetime(week.year, week.month, week.day, 9, 0, tzinfo=accounts.NAIROBI_TZ)

        @classmethod
        def now(cls, tz=None):
            return cls.at

    monkeypatch.setattr(accounts, "datetime", Clock)

    def noted(ending=week):
        return {s["slug"]: s["auto"] for s in c.get(f"/api/plan/{ending}").json()["sections"] if s.get("auto")}

    assert noted() == {}   # automatic work is off
    monkeypatch.setattr(accounts, "auto_enabled", lambda: True)
    for holder, said in (("jane@example.com", "you"), ("sam@example.com", "Sam")):
        accounts.auto_store.set_assignments({"digital_payments": holder}, accounts.users_db())
        got = noted()
        assert list(got) == ["digital_payments"] and got["digital_payments"]["to"] == [said]
        assert got["digital_payments"]["when"].startswith("Saturday ") and got["digital_payments"]["when"].endswith("from 00:15")
    assert noted(week - timedelta(weeks=1)) == {}
    Clock.at += timedelta(days=1, hours=11)   # Saturday 20:00, after the window
    assert noted() == {}


@pytest.mark.parametrize("touch", ["answered", "edited", "approved", "by an analyst"])
def test_a_draft_someone_worked_on_is_never_redrafted_by_itself(client, monkeypatch, touch):
    from datetime import datetime

    from api.scheduler import NAIROBI_TZ

    server, c, scheduler, drafted, _ = _late_week(client, monkeypatch)
    monkeypatch.setattr(server.snip_store, "list_snips", lambda week_end, root=None: [])
    scheduler.tick(now=datetime(2026, 12, 12, 8, 0, tzinfo=NAIROBI_TZ))
    period = "Week ending 2026-12-11"
    review = server.review_store.load_latest_review("digital_payments", period=period, db_path=server.DB)
    if touch == "answered":
        review.review_items[0].resolve("accept")
    elif touch == "edited":
        review.section["blocks"] = [{"id": "x", "edits": [{"kind": "edited"}]}]
    elif touch == "approved":
        review.decide("approved", review.flagged_count)
    else:
        review.section["drafted_from"]["automatic"] = False
    if touch in ("edited", "by an analyst"):
        review.run_id = None   # both save a new draft, as the app does
    server.review_store.save_review(review, section="digital_payments", db_path=server.DB)
    drafted.clear()
    name = _file_in(server, monkeypatch, "digital_payments")
    scheduler.tick(now=datetime(2026, 12, 12, 9, 0, tzinfo=NAIROBI_TZ))
    assert drafted == []
    assert c.get("/api/last/2026-12-11/digital_payments").json()["result"]["late"] == [name]   # told, not overruled


def test_a_redraft_that_keeps_failing_stops_at_the_retry_cap(client, monkeypatch):
    from datetime import datetime

    from api.scheduler import NAIROBI_TZ

    server, c, scheduler, drafted, _ = _late_week(client, monkeypatch)
    monkeypatch.setattr(server.snip_store, "list_snips", lambda week_end, root=None: [])
    monkeypatch.setenv("CYTONN_AUTO_MAX_RETRIES", "2")
    scheduler.tick(now=datetime(2026, 12, 12, 8, 0, tzinfo=NAIROBI_TZ))
    _file_in(server, monkeypatch, "digital_payments")
    tried = []

    def broken(d):
        tried.append(d.section)
        d.state, d.error = "failed", {"title": "no"}
        server.BUSY.release()

    monkeypatch.setattr(server, "work", broken)
    for hour in (9, 10, 11, 12):
        scheduler.tick(now=datetime(2026, 12, 12, hour, 0, tzinfo=NAIROBI_TZ))
    assert tried == ["digital_payments"] * 2


def test_a_figure_typed_after_a_draft_is_said_in_that_section_only_and_nothing_is_redrafted(client, monkeypatch):
    from datetime import datetime

    from api.scheduler import NAIROBI_TZ
    from cytonn_weekly.weekly import analyst

    server, c, scheduler, drafted, _ = _late_week(client, monkeypatch)
    monkeypatch.setattr(server.snip_store, "list_snips", lambda week_end, root=None: [])
    for slug in ("fixed_income", "equities"):
        server.work(_seated(server, slug))
    drafted.clear()
    analyst.save_form(server.week_of("2026-12-11"), {"fields": {"borrowing_target": "919.36"}}, server.ROOT)
    assert c.get("/api/last/2026-12-11/fixed_income").json()["result"]["late"] == ["typed figures"]
    assert c.get("/api/last/2026-12-11/equities").json()["result"]["late"] == []   # the other section's figures are its own
    scheduler.tick(now=datetime(2026, 12, 12, 10, 0, tzinfo=NAIROBI_TZ))
    assert drafted == ["digital_payments"]


def test_the_engines_wording_is_said_the_way_the_chat_works():
    from wording import plain

    assert plain("Type the analysts' range under \"This week's inputs\" on the start screen and draft again.") == \
        "Type the analysts' range here in the chat and say “redraft”."
    assert plain("x.pdf could not be read (ValueError: it lists 3 bonds; only one is read).") == "x.pdf could not be read (it lists 3 bonds; only one is read)."
    assert plain("CBK T-bill results (history store), fi.tbill.yield") == "CBK T-bill results, earlier weeks kept here"
    assert plain("Average change: last_0 is 8.7545 in analyst input typed on the weekly form (interbank rate) but 8.7585 in analyst input from "
                 "Fixed income workbook 'Liquidity'!C2; a human call is needed on which to use") == \
        "Average change: the figure typed here (interbank rate) says 8.7545, but the fixed income workbook 'Liquidity'!C2 says 8.7585. Please decide which is right"
    assert plain("settled between 2026-12-19 and 2026-12-25.") == "settled between 19 Dec 2026 and 25 Dec 2026."
    for kept in ("RESULTS-DATED-14-12-2026-1.pdf", "https://example.com/2026-12-11/story", "notes-2026-12-11.pdf", "yield 8.75% to 9.00%"):
        assert plain(kept) == kept


def test_a_bidding_range_without_a_percentage_is_sent_back(client):
    _, c = client
    res = c.post(f"/api/form/{friday()}", json={"notes": {"bidding_range": "560000"}})
    assert res.status_code == 422 and "560000" in res.json()["detail"]["card"]["why"]
    assert c.post(f"/api/form/{friday()}", json={"notes": {"bidding_range": ""}}).status_code == 200   # clearing it is allowed
    server = client[0]
    server.weekly_inputs.write_notes(server.week_of(friday()), {"bidding_range": "560000"}, server.ROOT)   # saved before the check existed
    assert "bidding_range" in [a.get("key") for a in server.asks_for("fixed_income", server.week_of(friday()))["asks"]]


def test_fixed_income_asks_only_what_the_week_needs(client, monkeypatch):
    server, c = client
    week = server.week_of("2026-12-18")
    monkeypatch.setattr(server, "fetch_cbk_tables", lambda week: [])
    monkeypatch.setattr(server.cbk_bulletin, "fetch_bulletin", lambda ending: (_ for _ in ()).throw(LookupError()))
    monkeypatch.setattr(server.threading, "Thread", lambda target, daemon: SimpleNamespace(start=target))   # the reading runs at once

    def prepared(bonds, prices):
        monkeypatch.setattr(server.tbond_prospectus, "fetch_prospectuses", bonds)
        monkeypatch.setattr(server.epra_prices, "fetch_prices", prices)
        got = c.post("/api/prepare/2026-12-18/fixed_income").json()
        return {a.get("key"): a for a in got["asks"]}, {a["key"] for a in got["optional"]}

    def broken(*a):
        raise LookupError("not there")

    asks, optional = prepared(broken, lambda *a: {})   # which bonds are on sale is not known: still asked, naming none
    assert asks["bidding_range"]["lead"] and "skip it" in asks["bidding_range"]["why"] and "FXD" not in asks["bidding_range"]["why"]
    assert "borrowing_redemptions" in optional and "borrowing_redemptions" not in asks   # rarely needed: skipping it is no gap
    assert not [k for k in optional if k.startswith("fuel_")] and "electricity_charge" in optional

    sale = {"prospectuses": [{"bonds": [{"issue": "FXD1/2019/015"}, {"issue": "FXD1/2019/020"}]}, {"issue": "FXD1/2026/030"}]}
    asks, optional = prepared(lambda *a: sale, broken)
    card = asks["bidding_range"]
    assert card["lead"] and not card["required"] and "FXD1/2019/015, FXD1/2019/020 and FXD1/2026/030" in card["why"].replace(", and", " and")
    assert "bidding_range" not in optional and "fuel_super_petrol" in optional   # EPRA could not be read, so they are offered
    asks, optional = prepared(lambda *a: {"prospectuses": []}, broken)   # no bond on sale: only an extra
    assert "bidding_range" in optional and "bidding_range" not in asks

    assert c.post("/api/form/2026-12-18", json={"notes": {"bidding_range": "12.6%-12.8%"}}).status_code == 200
    got = server.asks_for("fixed_income", week)
    assert "bidding_range" not in [a.get("key") for a in got["asks"] + got["optional"]]
    asks, optional = prepared(lambda *a: {"prospectuses": []}, lambda *a: {})   # EPRA read on a later try
    assert not [k for k in optional if k.startswith("fuel_")]


def test_a_bidding_range_goes_into_the_open_draft_and_changes_nothing_else(client, monkeypatch):
    from cytonn_weekly.common.computed import carried_block
    from cytonn_weekly.review.blocks import build_review, check_section, supplied_block, unavailable_block

    server, c = client
    monkeypatch.setattr(server, "begin", lambda d: pytest.fail("a redraft was started"))
    week = server.week_of(friday())
    send = lambda text: c.post(f"/api/form/{friday()}", json={"notes": {"bidding_range": text}}).json()
    assert send("12.1% to 12.2%")["placed"] is False   # no draft yet: the next one reads it
    title = "T-Bonds: recommended bidding range"
    blocks = [supplied_block("tbills", "T-Bills", "T-bills were oversubscribed."),
              {**unavailable_block("bidding_range", title, "None has been entered.", "Type it."), "numeral": "II"},
              carried_block("outlook", "Rates and outlook", "Rates have eased.", {"issue_id": 903, "published": "2026-12-13", "url": "https://x"})]
    content = {"section": "fixed_income", "title": "Fixed Income", "blocks": blocks, "summary": "T-bills were oversubscribed."}
    review = build_review(content, check_section(content))
    review.report_type, review.period = "weekly", server.period_of(week)
    review.review_items[-1].resolve("accept", "read it")
    first = server.review_store.save_review(review, section="fixed_income", db_path=server.DB)
    latest = lambda: server.review_store.load_latest_review("fixed_income", period=server.period_of(week), db_path=server.DB)

    assert send("Our range is 12.6%-12.8%.")["placed"] is True
    new = latest()
    was, now = {b["id"]: b for b in blocks}, {b["id"]: b for b in new.section["blocks"]}
    assert new.run_id != first and now["bidding_range"]["body_md"] == "Our range is 12.6%-12.8%." and now["bidding_range"]["numeral"] == "II"
    assert (now["tbills"], now["outlook"]) == (was["tbills"], was["outlook"])
    assert new.section["summary"] == "T-bills were oversubscribed.\n\nOur range is 12.6%-12.8%."   # the other place that repeats it
    assert new.review_items[-1].resolution_note == "read it" and not [i for i in new.review_items if title in i.ref and i.status == "flagged"]
    assert send("Our range is 13%-14%.")["placed"] is True and "13%-14%" in latest().section["summary"]   # typed again: replaced

    decided = latest()
    decided.decide("approved", decided.flagged_count)
    server.review_store.save_review(decided, section="fixed_income", db_path=server.DB)
    assert send("Our range is 15%-16%.")["placed"] is False and latest().run_id == decided.run_id   # an approved draft is never changed


def test_real_estate_on_the_local_model_is_refused_before_a_draft_starts(client, monkeypatch):
    server, c = client
    monkeypatch.setenv("CYTONN_LLM_PROVIDER", "local")
    monkeypatch.setattr(server, "setup_problem", lambda: None)
    res = c.post(f"/api/draft/{friday()}/real_estate")
    assert res.status_code == 409 and res.json()["detail"]["card"]["title"] == "Real Estate needs the production model"
    assert not server.DRAFTS
    hint = next(s for s in c.get(f"/api/plan/{friday()}").json()["sections"] if s["slug"] == "real_estate")["hint"]
    assert "ready" not in hint


@pytest.mark.skipif(not shutil.which("node"), reason="needs node to run the page's own function")
def test_a_draft_shows_one_line_for_each_part():
    js = (Path(__file__).resolve().parent / "static" / "app.js").read_text(encoding="utf-8")
    names = "\n".join(re.search(rf"^const {n} = .*?;$", js, re.M).group(0) for n in ("START", "END"))
    script = names + re.search(r"^function stepRow.*?^}", js, re.S | re.M).group(0) + """
    const rows = new Map(), seen = new Set();
    for (const [kind, label, detail] of [["run_started", ""], ["piece_started", "Yield chart"], ["part_skipped", "Yield chart", "too few points"],
      ["check_started", "Yield chart"], ["check_finished", "Yield chart"], ["piece_finished", "Liquidity"], ["check_started", "Liquidity"], ["check_finished", "Liquidity"],
      ["piece_started", "Policy"], ["piece_finished", "Policy", "Rates held"], ["check_started", "Rates held"], ["check_finished", "Rates held"],
      ["source_started", "CBK"], ["source_failed", "CBK", "no answer"], ["source_started", "NSE"]]) { const r = stepRow(rows, { kind, label, detail }, 1); if (r) seen.add(r); }
    console.log(JSON.stringify([...seen].map((r) => [r.label, r.state, r.detail])));"""
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True).stdout
    assert json.loads(out) == [["Yield chart", "skipped", "too few points"], ["Liquidity", "ok", ""], ["Policy", "ok", "Rates held"],
                               ["CBK", "bad", "no answer"], ["NSE", "open", ""]]


def test_the_charts_earlier_weeks_are_loaded_once_and_a_failure_never_stops_the_draft(client, monkeypatch):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend" / "tests"))
    import weekly_helpers
    from cytonn_weekly.history import store

    server, _ = client
    week = server.week_of(friday())
    asked, steps = [], []

    def cbk_down(*a, **k):
        asked.append(a[1])
        raise OSError("no connection")

    def cbk(db, start, end, get=None, apply=False):
        asked.append(start)
        store.record_many(db, [{"key": "fi.tbill.subscription", "subject": t, "unit": "pct", "section": "fixed_income", "cadence": "week",
                                "label": "x", "as_of": (week.ending - timedelta(days=4 + 7 * n)).isoformat(), "week_ending": week.ending.isoformat(),
                                "value": "100", "origin": "fetched", "source_kind": "source", "source_ref": "cbk", "confirmed_by": store.FETCHED}
                               for t in ("91-day", "182-day", "364-day") for n in range((week.ending - start).days // 7)])

    monkeypatch.setattr(server.tbills, "backfill", cbk)
    monkeypatch.setattr(server.reserves, "backfill", cbk_down)
    folder = server.weekly_inputs.week_dir(week, server.ROOT)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "fi_workbook.xlsx").write_bytes(weekly_helpers.fi_workbook_bytes())

    server.fill_chart_history(week, lambda kind, label, *a, **k: steps.append((kind, label)))
    assert len(asked) == 2 and [k for k, _ in steps].count(server.SOURCE_FAILED) == 1
    assert len(store.current(server.DB, "fi.interbank.rate", "")) > 0
    assert not store.current(server.DB, "fi.eurobond.yield", "2018_10y")   # only what the charts read

    server.weekly_inputs._write_manifest(week, server.ROOT, {"fi_workbook.xlsx": {"slot": "fi_workbook", "original_name": "FI.xlsx",
                                                                                "matches": True, "from_mailbox": True}})
    assert server.files_in_use(week, "fixed_income") == ["FI.xlsx (from the mailbox)"] and server.files_in_use(week, "focus") == []

    asked.clear()
    server.fill_chart_history(week)
    assert len(asked) == 1   # the T-bill results are in; only the reserves are tried again


def test_the_draft_reads_the_history_this_app_loaded(client, monkeypatch):
    from cytonn_weekly.fixed_income import weekly

    server, _ = client
    given = {}
    monkeypatch.setattr(weekly, "build_fixed_income_review", lambda *a, **k: given.update(k))
    ctx = server.DraftContext(report_type=server.WEEKLY, period="", db_path=server.DB, week_ending=server.week_of(friday()).ending)
    server.report_sections.spec_for(server.WEEKLY, "fixed_income").build(ctx)
    assert given["history_db"] == server.DB   # not the main tool's store, which the assistant never fills


def test_sources_that_differ_are_named_with_their_figures():
    from wording import flag_text, plain

    flag = SimpleNamespace(message="redemptions_kes_m: sources give different figures at 2dp; a human call is needed on which to use",
                           sources=[{"source": "CBK results", "normalized": "31874.15"}, {"source": "CBK's notice", "normalized": "31874.00"}])
    assert flag_text(flag) == "I used 31,874.15 from CBK results; CBK's notice says 31,874.00. Keep mine, or mark it as needing fixing"
    from cytonn_weekly.fixed_income import net_borrowing
    said = plain(net_borrowing.maturity_message("2026-10-12", "IFB1/2014/12", 15420.55))
    assert "IFB1/2014/12" in said and "“keep”" in said and "Other bond redemptions" not in said


@pytest.mark.parametrize("section", ["fixed_income", "equities", "real_estate", "digital_payments", "focus"])
def test_what_to_check_by_eye_is_gathered_by_part(client, section):
    server, _ = client
    refs = [f"Funds: as published: Fund {n}" for n in range(34)] + ["Liquidity: Rate (8.8%)", "A highlight"]
    review = SimpleNamespace(review_items=[SimpleNamespace(ref=r, status=server.NOT_AUTO_VERIFIED) for r in refs], section={"section": section})
    assert server.to_check(review, [{"title": "Funds: as published"}]) == [
        {"part": "Funds: as published", "count": 34, "rows": []}, {"part": "Liquidity", "count": 1, "rows": ["Rate (8.8%)"]},
        {"part": "A highlight", "count": 1, "rows": []}]


@pytest.mark.parametrize("section", ["fixed_income", "equities"])   # the two sections that read the bulletin
def test_a_bulletin_dated_before_a_closed_friday_is_found(client, monkeypatch, section):
    server, c = client
    monkeypatch.setattr(server, "fetch_cbk_tables", lambda week: [])
    monkeypatch.setattr(server, "look_ahead", lambda week: None)
    kept = []
    monkeypatch.setattr(server.weekly_inputs, "store", lambda week, slot, data, *a, **kw: kept.append(data))

    def fetch(day):
        if day != date(2026, 4, 2):
            raise LookupError("not listed")
        return b"pdf", "https://cbk.example/April-2-2026.pdf"

    monkeypatch.setattr(server.cbk_bulletin, "fetch_bulletin", fetch)
    got = c.post(f"/api/prepare/2026-04-03/{section}").json()   # Good Friday: CBK dated its bulletin the Thursday
    assert kept == [b"pdf"] and not [p for p in got["problems"] if "bulletin" in p["title"]]
    monkeypatch.setattr(server.cbk_bulletin, "fetch_bulletin", lambda day: (_ for _ in ()).throw(LookupError()))
    why = next(p["why"] for p in c.post(f"/api/prepare/2026-04-03/{section}").json()["problems"] if "bulletin" in p["title"])
    assert "3 Apr 2026 or 2 Apr 2026" in why


def test_a_blocked_sign_in_is_logged_once_a_minute_without_the_password(client, tmp_path, monkeypatch):
    server, _ = client
    import accounts
    import mmf
    from fastapi.testclient import TestClient

    monkeypatch.setattr(mmf, "MAIN_DATA", tmp_path / "main")
    monkeypatch.setenv("CYTONN_JWT_SECRET", "test-secret-test-secret-test-secret")
    monkeypatch.setenv("CYTONN_FRONT_PROXIES", "none")
    monkeypatch.setattr(accounts.getpass, "getpass", lambda prompt: "a-long-password")
    accounts.make_admin("boss@example.com", "Boss")
    c = TestClient(server.create_app())
    try:
        headers = {"X-Forwarded-For": "41.90.10.20"}
        def tried(email, password="hunter2-typed"):
            return c.post("/api/auth/login", json={"email": email, "password": password}, headers=headers)
        assert [tried("boss@example.com").status_code for _ in range(8)] == [401] * 5 + [429] * 3
        assert tried("boss@example.com").json()["detail"].startswith("Too many sign-in attempts. Try again in ")
        tried("my-secret-in-the-wrong-box")
        assert c.post("/api/auth/login", json={"email": "boss@example.com", "password": "a-long-password"}).status_code == 200   # another address
        shown = c.get("/api/activity").json()["entries"]
        blocked = [e for e in shown if e["action"] == "Sign-in blocked"]
        assert [(e["who"], e["detail"]) for e in blocked] == [("Boss", "Too many attempts, from 41.90.10.20")]
        assert "Unknown email" in [e["who"] for e in shown]
        assert "hunter2" not in str(shown) and "my-secret" not in str(shown)
    finally:
        c.close()
