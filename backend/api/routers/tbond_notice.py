from datetime import date
from typing import Optional

from fastapi import APIRouter, HTTPException
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response

from cytonn_weekly.fixed_income import tbond_notice
from cytonn_weekly.weekly.inputs import WeeklyInputs
from cytonn_weekly.weekly.week import week_for
from api.deps import Deps, failure_message

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def make_router(d: Deps) -> APIRouter:
    router = APIRouter()

    def week_of(text: str):
        try:
            friday = date.fromisoformat(text)
        except ValueError:
            raise HTTPException(422, "The week must be the Friday it ends on, written like 2026-12-11.")
        if friday.weekday() != 4:
            raise HTTPException(422, f"{text} is not a Friday. Give the Friday the week ends on.")
        return week_for(friday)

    async def notices(text: str) -> dict:
        week = week_of(text)
        folder = WeeklyInputs(week, d.root).results_dir
        try:
            return await run_in_threadpool(tbond_notice.build_notices, week.ending, folder, d.fi_fetchers)
        except Exception as exc:  # noqa: BLE001 - shown to the analyst, not swallowed
            raise HTTPException(502, f"CBK's T-bond results could not be read. {failure_message(exc)} Try again shortly.")

    @router.get("/api/tbond-notice/{friday}")
    async def get_notices(friday: str) -> dict:
        """The week's T-bond auctions (primary and switch), each with its drafted paragraphs and table.  Nothing is saved."""
        return await notices(friday)

    @router.get("/api/tbond-notice/{friday}/{value_date}/docx")
    async def get_docx(friday: str, value_date: str) -> Response:
        found = next((n for n in (await notices(friday))["notices"] if n["value_date"] == value_date), None)
        if found is None:
            raise HTTPException(404, f"There is no T-bond auction with value date {value_date} in the week ending {friday}.")
        name = tbond_notice.filename(found)
        return Response(tbond_notice.write_docx(found), media_type=DOCX,
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})

    return router
