from typing import Optional
from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from cytonn_weekly.review.model import CoordinatorReview
from cytonn_weekly.drafting import bedrock as bedrock_provider
from cytonn_weekly.periodic.executive_summary import SectionsNotApproved
from cytonn_weekly.digital_payments import review_run
from cytonn_weekly.report_types import week_ending_of
from cytonn_weekly.weekly.week import Week
from api import inbox_ingest
from api.problems import ProblemError
from api.runs import QUEUED, RUNNING
from api.deps import Deps, failure_message, uses_provider
from api.schemas import DraftRequest, RunRequest


def make_router(d: Deps) -> APIRouter:
    router = APIRouter()

    @router.post("/api/reviews/draft")
    def draft_review() -> dict:
        """Run the real pipeline (price fetch, drafting, checking) and save the result.

        Takes minutes, and spends real API budget unless CYTONN_LLM_PROVIDER=local.  The
        draft is saved on the server even if the client gives up waiting, so the start
        screen can offer it for resume afterwards.
        """
        def build() -> CoordinatorReview:
            try:
                with bedrock_provider.track_usage() as used:
                    review = review_run.build_digital_payments_review()
                if used.calls:
                    review.section["usage"] = bedrock_provider.usage_record(used, bedrock_provider.model_id())
                return review
            except Exception as exc:  # noqa: BLE001 - shown to the analyst, not swallowed
                raise ProblemError(502, f"The draft stopped. {failure_message(exc)}", "draft_failed")

        return d.run_draft("digital_payments", build)

    @router.post("/api/sections/{slug}/draft")
    def draft_section(slug: str, body: Optional[DraftRequest] = None) -> dict:
        """Run one section's real pipeline for one report and period, and save the result.

        Same guards as /api/reviews/draft.  The Executive Summary calls
        no provider, so it needs no API key and takes no draft slot; the summary refuses
        (409, naming each section) until every section it summarises is approved.
        """
        spec, ctx, report_type, period = d.resolve_draft(slug, body or DraftRequest())

        def build() -> CoordinatorReview:
            try:
                return d.build_tracked(spec, ctx, report_type, period)
            except SectionsNotApproved as exc:
                raise ProblemError(409, str(exc), "draft_sections_not_approved")
            except ValueError as exc:  # e.g. an unusable Focus topic
                raise ProblemError(422, str(exc), "draft_input_invalid")
            except Exception as exc:  # noqa: BLE001 - shown to the analyst, not swallowed
                raise ProblemError(502, f"The draft stopped. {failure_message(exc)}", "draft_failed")

        if not uses_provider(spec):
            return d.run_quick(build)
        return d.run_draft(slug, build, report_type, period)


    @router.post("/api/runs", status_code=202)
    def start_run(body: RunRequest) -> dict:
        """Start one section's draft in a worker thread and return its run id at once.

        Takes what POST /api/sections/{slug}/draft takes (with the section in the body) and
        refuses the same things before anything starts.  409 if this section of this report
        is already running or queued here, or if ``provider`` names a provider the API is not
        configured for.  With every drafting seat taken the run waits in the queue (202,
        ``state: "queued"``, ``position``); 429 when the queue is full.  A failure once the draft is under
        way (sections not yet approved for an Executive Summary, a source that is down) is
        the run's ``run_failed`` event, not an HTTP error.
        """
        friday = week_ending_of(body.period) if body.report_type == "weekly" else None
        if friday is not None and inbox_ingest.ingest_configured():
            try:   # pick up whatever has arrived since the last scheduled pass, so the draft reads the week's newest files
                inbox_ingest.ingest_week(Week(friday), inputs_root=d.root, db_path=d.db_path, snips_root=d.snips_dir)
            except Exception:  # noqa: BLE001 - a mailbox glitch never stops a draft
                pass
        run, position = d.enqueue_run(body)
        return {"run_id": run.run_id, "state": run.status, "position": position}

    @router.post("/api/runs/{run_id}/cancel")
    def cancel_run(run_id: str) -> dict:
        """Take a queued run out of the queue.  A running draft cannot be stopped (409): it is saved when it finishes."""
        run = d.find_run(run_id)
        with d.seats:
            at = next((i for i, (r, _, _) in enumerate(d.waiting) if r is run), None)
            if at is not None:
                del d.waiting[at]
        if at is None:
            raise HTTPException(409, "A running draft cannot be stopped. It is saved when it finishes."
                                if run.status == RUNNING else "This draft has already ended, so there is nothing to cancel.")
        run.fail("Cancelled while it waited for a drafting seat, before it started. Nothing was drafted.")
        return {"run_id": run.run_id, "status": run.status}

    @router.get("/api/runs/{run_id}")
    def get_run(run_id: str) -> dict:
        """The run's status, every event so far, and (once finished) the saved review's id and dev-draft mark.  A queued run
        carries its ``position`` (1 is next)."""
        run = d.find_run(run_id)
        out = run.to_dict()
        if run.status == RUNNING:  # the server's count, so a screen that opens late or reloads still shows the true time
            out["elapsed_seconds"] = max(0, int(d.clock() - run.started_at))
            out["stale"] = out["elapsed_seconds"] >= d.draft_stale_after
        out["position"] = d.queue_position(run) if run.status == QUEUED else None
        return out

    @router.get("/api/runs/{run_id}/events")
    def run_events(run_id: str) -> StreamingResponse:
        """Server-Sent Events: the events already recorded, then each new one, closing after the run ends."""
        return StreamingResponse(
            d.find_run(run_id).stream(d.run_keepalive),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    return router
