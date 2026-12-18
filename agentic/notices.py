from __future__ import annotations

import logging
import os
import sys
import threading
import uuid
from datetime import date, datetime
from types import SimpleNamespace
from typing import Any, Callable

from fastapi.responses import FileResponse

from cytonn_weekly.fixed_income import notice_store
from cytonn_weekly.fixed_income.notice_progress import Progress
from cytonn_weekly.weekly.inputs import WeeklyInputs
from cytonn_weekly.weekly.week import week_for

import accounts
import mmf

log = logging.getLogger("agentic")
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
JOBS: dict[str, dict[str, Any]] = {}
_LOCK = threading.Lock()


def every() -> int:
    """Seconds between looks at CBK: CYTONN_NOTICE_POLL_MINUTES, the main tool's own setting (1 to 180, default 15)."""
    from api.scheduler import notice_poll_minutes

    return notice_poll_minutes() * 60


def watching() -> bool:
    """Off unless asked for: while the old tool is still running its own watch, a second one would email the team twice."""
    return "1" in (os.environ.get("CYTONN_NOTICE_WATCH", "").strip(), os.environ.get("CYTONN_AUTO_DRAFT_ENABLED", "").strip())


def start_watch(stop: threading.Event) -> None:
    # The main tool's own watcher, pointed at the main tool's data, recipients (its local app.db) and sent log.
    sys.path.insert(0, str(mmf.MAIN_DATA.parent))
    from api.notice_watch import NoticeWatcher

    from cytonn_weekly import env

    env.load_env(quiet=True)
    watcher = NoticeWatcher(SimpleNamespace(root=mmf.ROOT, db_path=accounts.users_db(), fi_fetchers=None, send_email=None))

    def loop() -> None:
        while True:
            try:
                watcher.tick()
            except Exception as exc:  # noqa: BLE001 - the next look tries again
                log.warning("the CBK watch failed: %s", type(exc).__name__)
            if stop.wait(every()):
                return

    threading.Thread(target=loop, daemon=True).start()


def register(app: Any, card: Callable[..., dict], refuse: Callable[..., Exception], failure: Callable[[Exception], str]) -> None:
    def kind_of(kind: str) -> str:
        if kind not in notice_store.MODULES:
            raise refuse(404, card("I don't have that page", f"There is no notice called {kind}.", ["Pick one under Tools."], tone="warn"))
        return kind

    def page(kind: str) -> dict[str, Any]:
        return {"title": notice_store.TITLES[kind], "check": notice_store.load_checks(mmf.ROOT).get(kind), "watching": watching(),
                "history": notice_store.history(kind, mmf.ROOT)}

    def run(job: dict[str, Any], kind: str, day: date) -> None:
        def sink(steps: list) -> None:
            job["steps"] = steps

        now = lambda: datetime.now(notice_store.NAIROBI_TZ)
        try:
            folder = WeeklyInputs(week_for(None, day), mmf.ROOT).results_dir
            result = notice_store.MODULES[kind].build_notices(day, folder, None, Progress(sink))
            for notice in result["notices"]:
                notice_store.save_docx(kind, notice, mmf.ROOT)
            found = [n["value_date"] for n in result["notices"]]
            notice_store.record_check(kind, mmf.ROOT, now(), "found" if found else "waiting",
                                      f"Checked by hand: result for {', '.join(found)} drafted, not emailed." if found else "Checked by hand: nothing published for that day yet.")
            job.update(status="done", found=found, warnings=result["warnings"])
        except Exception as exc:  # noqa: BLE001 - shown to the analyst as a card
            job.update(status="failed", error=card("I couldn't read CBK's results", failure(exc), ["Check your internet connection.", "Say “check CBK” to try again."]))

    @app.get("/api/notice/{kind}")
    def get_page(kind: str) -> dict[str, Any]:
        return page(kind_of(kind))

    @app.post("/api/notice/{kind}/check")
    def check(kind: str, day: str = "") -> dict[str, Any]:
        kind = kind_of(kind)
        try:
            when = date.fromisoformat(day) if day else datetime.now(notice_store.NAIROBI_TZ).date()
        except ValueError:
            raise refuse(422, card("That isn't a date I can read", f"{day!r} is not a date like 2026-12-10.", ["Say “check 2026-12-10”, or just “check CBK”."], tone="warn"))
        with _LOCK:
            running = next((j for j in JOBS.values() if j["kind"] == kind and j["status"] == "running"), None)
            if running:
                return {"id": running["id"]}
            while len(JOBS) >= 40:
                JOBS.pop(next(iter(JOBS)))
            job = {"id": uuid.uuid4().hex[:12], "kind": kind, "status": "running", "steps": [], "found": [], "warnings": [], "error": None}
            JOBS[job["id"]] = job
        threading.Thread(target=run, args=(job, kind, when), daemon=True).start()
        return {"id": job["id"]}

    @app.get("/api/notice-job/{job_id}")
    def get_job(job_id: str) -> dict[str, Any]:
        job = JOBS.get(job_id)
        if job is None:
            raise refuse(404, card("I lost that check", "The server restarted since it began.", ["Say “check CBK” again."], tone="warn"))
        return dict(job)

    @app.get("/api/notice/{kind}/{value_date}.docx")
    def get_file(kind: str, value_date: str) -> FileResponse:
        kind = kind_of(kind)
        try:
            date.fromisoformat(value_date)
            path = notice_store.docx_path(kind, value_date, mmf.ROOT)
        except ValueError:
            path = None
        if path is None or not path.is_file():
            raise refuse(404, card("There's no Word file for that date", "I haven't drafted it.", ["Say “check CBK” first."], tone="info"))
        return FileResponse(path, media_type=DOCX, filename=notice_store.MODULES[kind].filename({"value_date": value_date}))
