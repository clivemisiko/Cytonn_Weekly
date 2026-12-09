from __future__ import annotations

from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from cytonn_weekly import auto_store
from cytonn_weekly.report_sections import SECTIONS
from cytonn_weekly.weekly.week import Week

from api import auth, inbox_ingest
from api.deps import Deps
from api.notify import notify_section_assigned
from api.scheduler import NAIROBI_TZ, assignment_friday, mark_requested
from api.section_requirements import required_files


class AssignmentsBody(BaseModel):
    assignments: dict[str, Optional[str]] = Field(default_factory=dict)


def make_router(d: Deps) -> APIRouter:
    router = APIRouter()

    @router.get("/api/assignments")
    def get_assignments(user: dict = Depends(auth.require_reviewer)) -> dict:
        period = f"Week ending {assignment_friday().isoformat()}"
        analysts = [u for u in auto_store.list_users_for_notification(d.db_path) if u["role"] == "analyst"]
        return {
            "period": period,
            "assignments": auto_store.list_assignments(d.db_path),
            "analysts": analysts,
            "required": {spec.slug: required_files(spec.slug) for spec in SECTIONS},
            "writes_own": [spec.slug for spec in SECTIONS if spec.needs_topic],
        }

    @router.put("/api/assignments")
    def put_assignments(body: AssignmentsBody, user: dict = Depends(auth.require_reviewer)) -> dict:
        before = {a["slug"]: (a["current_analyst"] or "").lower() for a in auto_store.list_assignments(d.db_path)}
        try:
            updated = auto_store.set_assignments(body.assignments, d.db_path)
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        friday = assignment_friday()
        period = f"Week ending {friday.isoformat()}"
        users = {u["email"].lower(): u for u in auto_store.list_users_for_notification(d.db_path)}
        sent: list[str] = []
        own = {spec.slug for spec in SECTIONS if spec.needs_topic}
        for row in updated:
            email = (row["current_analyst"] or "").lower()
            if not email or email == before.get(row["slug"]) or email not in users:
                continue
            ok = notify_section_assigned(
                analyst=users[email], section_title=row["title"], required=required_files(row["slug"]), writes_own=row["slug"] in own, period=period,
                intake_address=inbox_ingest.intake_address(), assigned_by=(users.get((user.get("email") or "").lower()) or {}).get("name") or "A reviewer",
                send_email=d.send_email,
            )
            if ok:
                sent.append(row["slug"])
                mark_requested(d.root, Week(friday), row["slug"], datetime.now(NAIROBI_TZ))
        return {"assignments": updated, "emailed": sent}

    return router
