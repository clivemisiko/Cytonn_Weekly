"""The daily money market fund ranking: upload a snip of any newspaper's fund table, read it, correct it, get the one-page PDF.

Separate from the weekly report's inputs (fixed_income/mmf_daily.py has the rules).  A day is addressed by its ISO date; the upload is the
request body itself, as the weekly inputs' uploads are.  Errors are plain ``{"detail": sentence}`` bodies.
"""

from typing import Optional

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response

from cytonn_weekly.fixed_income import mmf_daily
from cytonn_weekly.weekly.inputs import InputError
from api.deps import Deps, failure_message
from api.schemas import MmfEdits


def make_router(d: Deps) -> APIRouter:
    router = APIRouter()

    def day_of(text: str):
        try:
            return mmf_daily.parse_day(text)
        except InputError as exc:
            raise HTTPException(422, str(exc))

    @router.get("/api/mmf-ranking")
    def mmf_history() -> dict:
        """The days that have a ranking, newest first."""
        return {"days": mmf_daily.history(d.root)}

    @router.get("/api/mmf-ranking/{day}")
    def get_mmf_day(day: str) -> dict:
        return mmf_daily.state(day_of(day), d.root)

    @router.put("/api/mmf-ranking/{day}")
    async def upload_mmf_snip(day: str, request: Request, source: str = Query(default="", max_length=200)) -> dict:
        """Upload the day's snip (PNG or JPEG, judged by its first bytes): the file is the request body.  It replaces the last one and everything made from it."""
        when = day_of(day)
        too_big = f"The image is over the {mmf_daily.MAX_BYTES // 1_048_576} MB limit. Save a smaller copy and upload that."
        declared = request.headers.get("content-length")
        if declared and declared.isdigit() and int(declared) > mmf_daily.MAX_BYTES:
            raise HTTPException(413, too_big)
        data = await request.body()
        if len(data) > mmf_daily.MAX_BYTES:
            raise HTTPException(413, too_big)
        try:
            await run_in_threadpool(mmf_daily.store, when, data, source, d.root)
        except InputError as exc:
            raise HTTPException(422, str(exc))
        return mmf_daily.state(when, d.root)

    @router.get("/api/mmf-ranking/{day}/image")
    def mmf_snip_image(day: str) -> Response:
        stored = mmf_daily.image(day_of(day), d.root)
        if stored is None:
            raise HTTPException(404, "no snip has been uploaded for this day")
        media = {"png": "image/png", "jpeg": "image/jpeg"}[stored[1]]
        return Response(stored[0], media_type=media, headers={"Cache-Control": "no-store"})

    @router.delete("/api/mmf-ranking/{day}")
    def delete_mmf_day(day: str) -> dict:
        when = day_of(day)
        if not mmf_daily.remove(when, d.root):
            raise HTTPException(404, "nothing has been uploaded for this day")
        return mmf_daily.state(when, d.root)

    @router.post("/api/mmf-ranking/{day}/read")
    async def read_mmf_snip(day: str) -> dict:
        """Read the uploaded snip (OCR, about a minute).  The reading is shown for the analyst to correct; nothing is ranked yet."""
        when = day_of(day)
        try:
            await run_in_threadpool(mmf_daily.read, when, d.root, d.read_mmf_page)
        except InputError as exc:
            raise HTTPException(409, str(exc))
        except Exception as exc:  # noqa: BLE001 - shown to the analyst, not swallowed
            raise HTTPException(422, f"The snip could not be read. {failure_message(exc)} Upload a clearer or tighter crop of the table.")
        return mmf_daily.state(when, d.root)

    @router.put("/api/mmf-ranking/{day}/edits")
    def put_mmf_edits(day: str, body: MmfEdits) -> dict:
        when = day_of(day)
        try:
            mmf_daily.set_edits(when, body.fixes, body.typed, d.root, body.absent)
        except InputError as exc:
            raise HTTPException(422, str(exc))
        return mmf_daily.state(when, d.root)

    @router.post("/api/mmf-ranking/{day}/generate")
    def generate_mmf(day: str) -> dict:
        """Rank the corrected reading and make the day's PDF.  422, listing what is still open, otherwise."""
        when = day_of(day)
        try:
            mmf_daily.generate(when, d.root)
        except InputError as exc:
            raise HTTPException(422, str(exc))
        return mmf_daily.state(when, d.root)

    @router.get("/api/mmf-ranking/{day}/pdf")
    def mmf_pdf(day: str, download: bool = Query(default=False)) -> Response:
        when = day_of(day)
        data = mmf_daily.pdf(when, d.root)
        if data is None:
            raise HTTPException(404, "no ranking has been made for this day")
        name = f"MMF Ranking {when.strftime('%d %B %Y').lstrip('0')}.pdf"
        disposition = f'{"attachment" if download else "inline"}; filename="{name}"'
        return Response(data, media_type="application/pdf", headers={"Content-Disposition": disposition, "Cache-Control": "no-store"})

    return router
