import threading
import uuid
from datetime import date
from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from cytonn_weekly.fixed_income import notice_store
from cytonn_weekly.fixed_income.notice_progress import Progress
from cytonn_weekly.weekly.inputs import WeeklyInputs
from cytonn_weekly.weekly.week import week_for
from api.deps import Deps, failure_message

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
KEEP_JOBS = 40


def make_router(d: Deps) -> APIRouter:
    router = APIRouter()
    jobs: dict[str, dict[str, Any]] = {}
    lock = threading.Lock()

    def kind_of(kind: str) -> str:
        if kind not in notice_store.MODULES:
            raise HTTPException(404, f"There is no notice called {kind}.")
        return kind

    def run(job_id: str, kind: str, day: date) -> None:
        job = jobs[job_id]

        def sink(steps: list) -> None:
            with lock:
                job["steps"] = steps

        folder = WeeklyInputs(week_for(None, day), d.root).results_dir
        try:
            result = notice_store.MODULES[kind].build_notices(day, folder, d.fi_fetchers, Progress(sink))
            for notice in result["notices"]:
                notice_store.save_docx(kind, notice, d.root)
                notice["docx_url"] = f"/api/notice-files/{kind}/{notice['value_date']}.docx"
            with lock:
                job.update(status="done", result=result)
        except Exception as exc:  # noqa: BLE001 - shown on the page, not swallowed
            with lock:
                job.update(status="failed", error=f"CBK's results could not be read. {failure_message(exc)} Try again shortly.")

    @router.post("/api/notices/{kind}/jobs")
    def start(kind: str, day: str) -> dict:
        """Start a check of CBK for the auctions around ``day`` (any day).  The steps are read from /api/notices/jobs/{id}."""
        kind = kind_of(kind)
        try:
            when = date.fromisoformat(day)
        except ValueError:
            raise HTTPException(422, "The date must be written like 2026-12-10.")
        job_id = uuid.uuid4().hex[:12]
        with lock:
            while len(jobs) >= KEEP_JOBS:
                jobs.pop(next(iter(jobs)))
            jobs[job_id] = {"job_id": job_id, "kind": kind, "day": day, "status": "running", "steps": [], "result": None, "error": None}
        threading.Thread(target=run, args=(job_id, kind, when), daemon=True).start()
        return {"job_id": job_id}

    @router.get("/api/notices/jobs/{job_id}")
    def get_job(job_id: str) -> dict:
        with lock:
            job = jobs.get(job_id)
            if job is None:
                raise HTTPException(404, "That check is no longer kept. Start it again.")
            return dict(job)

    @router.get("/api/notices/{kind}/status")
    def watch_status(kind: str) -> dict:
        """What the automatic watcher did at its latest look at CBK for this kind (null before its first look)."""
        kind = kind_of(kind)
        return {"check": notice_store.load_checks(d.root).get(kind)}

    @router.get("/api/notices/{kind}/history")
    def history(kind: str) -> dict:
        kind = kind_of(kind)
        rows = notice_store.history(kind, d.root)
        for row in rows:
            row["docx_url"] = f"/api/notice-files/{kind}/{row['value_date']}.docx"
        return {"notices": rows}

    @router.get("/api/notice-files/{kind}/{value_date}.docx")
    def get_file(kind: str, value_date: str) -> FileResponse:
        kind = kind_of(kind)
        try:
            date.fromisoformat(value_date)
        except ValueError:
            raise HTTPException(404, "No such file.")
        path = notice_store.docx_path(kind, value_date, d.root)
        if not path.is_file():
            raise HTTPException(404, f"No Word file has been made for the {notice_store.TITLES[kind]} of {value_date}. Check CBK first.")
        name = notice_store.MODULES[kind].filename({"value_date": value_date})
        return FileResponse(path, media_type=DOCX, filename=name)

    return router
