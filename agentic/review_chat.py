from __future__ import annotations

from typing import Any, Callable

from fastapi import Request

from cytonn_weekly.charts import store as chart_store
from cytonn_weekly.report_types import WEEKLY
from cytonn_weekly.review import store as review_store
from cytonn_weekly.review.blocks import UNAVAILABLE_PART
from cytonn_weekly.review.model import ACCEPT, APPROVED, FIX_NEEDED, FLAGGED, NOT_AUTO_VERIFIED, REJECTED
from cytonn_weekly.weekly import sentence_edit

import triage
from wording import flag_text, plain, without_command


def view(review: Any) -> dict[str, Any]:
    def shown(n: int, i: Any) -> dict[str, Any]:
        why = [flag_text(f) for f in i.detail] if isinstance(i.detail, list) else [plain(i.detail)] if i.detail else []
        can = []
        if i.status == FLAGGED and sentence_edit.can_edit(review, n):
            can += ["change", "remove"]
        if i.kind == "carried_text" and sentence_edit.can_edit_paragraph(review, n):
            can.append("change")
        if i.kind in ("claim", "highlight_claim") and sentence_edit.can_remove_finding(review, n):
            can.append("drop")
        text = (i.context or {}).get("text", "")
        return {"index": n, "level": triage.level(i), "undrawn": i.ref.endswith(": not drawn"), "ref": i.ref, "status": i.status, "why": why, "resolution": i.resolution, "can": can,
                "text": plain(text) if i.kind == UNAVAILABLE_PART else text, "quote": (i.context or {}).get("cited_text", ""), "url": (i.context or {}).get("url", "")}

    items = [shown(n, i) for n, i in enumerate(review.review_items)]
    flagged = sorted((i for i in items if i["status"] == FLAGGED), key=lambda i: triage.LEVELS.index(i["level"]))
    asked, rows = {i["ref"] for i in flagged}, triage.groups(review)
    # on the result card but with no item to answer, so the review names them before it starts
    also = [{**m, "level": level} for level in (triage.FIX, triage.LOOK) for m in rows[level]
            if m["ref"] not in asked and not m["ref"].endswith(": not written")]
    return {"run_id": review.run_id, "decision": review.decision, "flagged": flagged, "also": also,
            "unverified": [i for i in items if i["status"] == NOT_AUTO_VERIFIED]}


def register(app: Any, card: Callable[..., dict], refuse: Callable[..., Exception], where: Callable[[str, str], tuple[str, str]],
             db: Callable[[], Any], notify: Callable[..., None], by: Callable[[int], str]) -> None:
    def latest(week_ending: str, section: str) -> Any:
        section, period = where(week_ending, section)
        review = review_store.load_latest_review(section, report_type=WEEKLY, period=period, db_path=db())
        if review is None:
            raise refuse(404, card("There's no draft to review yet", "I haven't drafted this section for this week.",
                                   ["Draft it first, then say “review”."], tone="info"))
        return review

    def open_review(week_ending: str, section: str, run_id: Any) -> Any:
        """The draft the analyst is looking at, still open: a redraft or a decision since the card was shown is refused."""
        review = latest(week_ending, section)
        if review.run_id != run_id:
            raise refuse(409, card("That draft has been replaced", "There is a newer version of this section.", ["Say “review” to see it."], tone="warn"))
        if review.decision:
            raise refuse(409, card(f"This section was already {review.decision}", "A decided draft isn't changed.", ["Say “redraft” for a new one."], tone="warn"))
        return review

    def save(review: Any) -> None:
        new = review.run_id is None
        review_store.save_review(review, section=review.section.get("section", "digital_payments"), db_path=db())
        if new:
            chart_store.persist(review)

    def signed(review: Any) -> dict[str, Any]:
        return {**view(review), "by": by(review.run_id) if review.decision else ""}

    @app.get("/api/review/{week_ending}/{section}")
    def get_review(week_ending: str, section: str) -> dict[str, Any]:
        return signed(latest(week_ending, section))


    @app.post("/api/review/{week_ending}/{section}/item")
    async def change(week_ending: str, section: str, request: Request) -> dict[str, Any]:
        body = await request.json()
        review = open_review(week_ending, section, body.get("run_id"))
        n, action, text = body.get("index"), body.get("action"), str(body.get("text") or "").strip()
        left_out = ""
        if action == "change":
            text, left_out = without_command(text)
        if not isinstance(n, int) or not 0 <= n < len(review.review_items):
            raise refuse(422, card("I can't find that item", "It isn't in this draft.", ["Say “review” to start again."], tone="warn"))
        item = view(review)
        can = next((i["can"] for i in item["flagged"] + item["unverified"] if i["index"] == n), [])
        try:
            if action in ("keep", "fix"):
                review.review_items[n].resolve(ACCEPT if action == "keep" else FIX_NEEDED, text or None)
                save(review)
            elif action in can:
                if action == "drop":
                    done = sentence_edit.remove_finding(review, n, None)
                elif action == "change" and review.review_items[n].kind == "carried_text":
                    done = sentence_edit.apply_paragraph(review, n, text, None)
                else:
                    done = sentence_edit.apply(review, n, sentence_edit.EDIT if action == "change" else sentence_edit.REMOVE, text or None, None)
                review = done.review
                review.report_type, review.period = WEEKLY, where(week_ending, section)[1]
                save(review)
            else:
                raise refuse(422, card("I can't do that to this item", "A figure in a table is fixed at its source, not by hand.",
                                       ["Say “keep”, or “needs fixing” with a note."], tone="warn"))
        except sentence_edit.SentenceError as exc:
            raise refuse(422, card("I couldn't make that change", str(exc), ["Try the wording again, or keep it."], tone="warn"))
        return {**view(review), "left_out": left_out}

    @app.post("/api/review/{week_ending}/{section}/decide")
    async def decide(week_ending: str, section: str, request: Request) -> dict[str, Any]:
        body = await request.json()
        review = open_review(week_ending, section, body.get("run_id"))
        decision = APPROVED if body.get("decision") == APPROVED else REJECTED
        try:
            review.decide(decision, body.get("flagged"))
        except ValueError as exc:
            raise refuse(409, card("I can't record that yet", str(exc), ["Say “review” and look again."], tone="warn"))
        save(review)
        notify(request, review, decision)
        return signed(review)
