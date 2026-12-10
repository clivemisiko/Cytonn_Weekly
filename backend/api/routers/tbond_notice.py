from datetime import date, timedelta
from typing import Optional

from fastapi import APIRouter, HTTPException
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response

from cytonn_weekly.fixed_income import tbill_notice, tbond_notice
from cytonn_weekly.weekly.inputs import WeeklyInputs
from cytonn_weekly.weekly.week import week_for
from api.deps import Deps, failure_message

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def make_router(d: Deps) -> APIRouter:
    router = APIRouter()

    def week_of(text: str):
        """Any day names its week: the Friday on or after a weekday, the Friday just gone for a weekend."""
        try:
            day = date.fromisoformat(text)
        except ValueError:
            raise HTTPException(422, "The date must be written like 2026-12-10.")
        return week_for(day + timedelta(days=4 - day.weekday()))

    async def notices(text: str, module=tbond_notice, what: str = "T-bond") -> dict:
        week = week_of(text)
        folder = WeeklyInputs(week, d.root).results_dir
        try:
            return await run_in_threadpool(module.build_notices, week.ending, folder, d.fi_fetchers)
        except Exception as exc:  # noqa: BLE001 - shown to the analyst, not swallowed
            raise HTTPException(502, f"CBK's {what} results could not be read. {failure_message(exc)} Try again shortly.")

    async def docx_of(friday: str, value_date: str, module, what: str) -> Response:
        found = next((n for n in (await notices(friday, module, what))["notices"] if n["value_date"] == value_date), None)
        if found is None:
            raise HTTPException(404, f"There is no {what} auction with value date {value_date} in the week ending {friday}.")
        return Response(module.write_docx(found), media_type=DOCX,
                        headers={"Content-Disposition": f'attachment; filename="{module.filename(found)}"'})

    @router.get("/api/tbond-notice/{friday}")
    async def get_notices(friday: str) -> dict:
        """The week's T-bond auctions (primary and switch), each with its drafted paragraphs and table.  Nothing is saved."""
        return await notices(friday)

    @router.get("/api/tbond-notice/{friday}/{value_date}/docx")
    async def get_docx(friday: str, value_date: str) -> Response:
        return await docx_of(friday, value_date, tbond_notice, "T-bond")

    @router.get("/api/tbill-notice/{friday}")
    async def get_tbill_notices(friday: str) -> dict:
        """The week's T-bill auction (Thursday's), drafted as the T-bill performance notice.  Nothing is saved."""
        return await notices(friday, tbill_notice, "T-bill")

    @router.get("/api/tbill-notice/{friday}/{value_date}/docx")
    async def get_tbill_docx(friday: str, value_date: str) -> Response:
        return await docx_of(friday, value_date, tbill_notice, "T-bill")

    return router
