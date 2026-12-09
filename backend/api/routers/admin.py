from __future__ import annotations

import re
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from cytonn_weekly import auto_store, run_cost
from cytonn_weekly.report_sections import SECTIONS
from cytonn_weekly.report_types import WEEKLY

from api import auth, inbox_ingest
from api.deps import Deps
from api.scheduler import AutoScheduler, schedule_settings, target_period


class SectionAssignmentsBody(BaseModel):
    assignments: dict[str, Optional[str]] = Field(default_factory=dict)


def _format_runs(period: str, db_path) -> list[dict]:
    by_slug = auto_store.list_auto_runs(WEEKLY, period, db_path)
    out = []
    for spec in SECTIONS:
        row = by_slug.get(spec.slug)
        if row is not None:
            out.append({**row, "section_title": spec.title})
        else:
            out.append({
                "report_type": WEEKLY,
                "period": period,
                "section": spec.slug,
                "section_title": spec.title,
                "status": "not_started",
                "run_id": None,
                "review_id": None,
                "attempts": 0,
                "last_error": None,
                "next_retry_at": None,
                "notified_at": None,
                "updated_at": None,
            })
    return out


def make_router(d: Deps, scheduler: AutoScheduler) -> APIRouter:
    router = APIRouter(dependencies=[Depends(auth.require_admin)])

    @router.get("/api/admin/schedule")
    def get_schedule() -> dict:
        _, period = target_period()
        return {
            "schedule": {
                **schedule_settings(),
                "ingest_enabled": inbox_ingest.ingest_configured(),
                "next_run_at": scheduler.next_run_at(),
            },
            "period": period,
            "assignments": auto_store.list_assignments(d.db_path),
            "runs": _format_runs(period, d.db_path),
        }

    @router.get("/api/admin/costs")
    def get_costs(month: Optional[str] = None) -> dict:
        if month is not None and not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month):
            raise HTTPException(422, "month must look like 2026-12")
        return run_cost.summary(d.db_path, month)

    @router.put("/api/admin/sections/assignments")
    def update_assignments(body: SectionAssignmentsBody) -> dict:
        try:
            updated = auto_store.set_assignments(body.assignments, d.db_path)
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        return {"assignments": updated}

    @router.post("/api/admin/schedule/run-now")
    def run_now() -> dict:
        _, period = target_period()
        scheduler.tick(force=True)
        return {
            "period": period,
            "runs": _format_runs(period, d.db_path),
        }

    return router
