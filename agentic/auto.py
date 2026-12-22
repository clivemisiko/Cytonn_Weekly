from __future__ import annotations

import functools
import logging
import threading
import uuid
from datetime import date
from types import SimpleNamespace
from typing import Any, Callable

from api import inbox_ingest
from api.notify import notify_draft_unsettled, notify_section_failed, notify_section_finished
from api.scheduler import AutoScheduler, auto_enabled, max_retries, poll_minutes
from cytonn_weekly import auto_store
from cytonn_weekly.digital_payments.delivery import is_dev_mode_review
from cytonn_weekly.report_sections import BY_SLUG
from cytonn_weekly.review import store as review_store
from cytonn_weekly.weekly.week import week_for

import accounts
import activity
import edited

log = logging.getLogger("agentic")

REMIND_AFTER_HOURS = 4   # from a draft being downloaded or emailed to the one reminder that nobody settled it
AUTOMATIC = "Automatic"   # who an automatic draft is recorded as drafted by

# The main tool's automatic work (mailbox pickup, drafting when files are in, the request, reminder and alert emails,
# the draft-ready and approval emails), run here on this app's drafts and the shared accounts.


def build(server: Any, send: Any = None) -> AutoScheduler:
    """``server`` is the app's module: its data folders and its one-draft-at-a-time worker."""
    people = accounts.users_db()

    def enqueue(request: Any, *, is_auto: bool, on_registered: Callable[[Any], None]) -> None:
        week = week_for(date.fromisoformat(request.period.rsplit(" ", 1)[-1]))
        server.BUSY.acquire()   # one draft at a time; this is the scheduler's own thread, so it can wait
        d = server.Draft(id=uuid.uuid4().hex, section=request.section, week=week, by=AUTOMATIC)
        server.DRAFTS[d.id] = d
        on_registered(SimpleNamespace(run_id=d.id, status="running"))
        server.work(d)   # releases BUSY
        activity.record(server.DATA / "history.db", AUTOMATIC, "Drafted the section" if d.state == "done" else "Automatic draft failed",
                        d.section, week.ending.isoformat())
        title = BY_SLUG[d.section].title
        record = auto_store.list_auto_runs("weekly", request.period, server.DB)[d.section]
        review = d.state == "done" and review_store.load_latest_review(d.section, period=request.period, db_path=server.DB)
        if not review:
            if record["attempts"] >= max_retries():
                notify_section_failed(people, section_slug=d.section, section_title=title, period=request.period,
                                      error_message=(d.error or {}).get("title", "Draft failed"), attempts=record["attempts"], send_email=send)
            raise RuntimeError("the draft failed")   # the scheduler records it and tries again
        if auto_store.claim_notification("weekly", request.period, d.section, d.id, server.DB):
            notify_section_finished(people, section_slug=d.section, section_title=title, period=request.period, review=review,
                                    is_dev=is_dev_mode_review(review), send_email=send,
                                    on_attachment=lambda path, to: edited.hand_out(server.DATA, d.section, week.ending.isoformat(), path, "emailed", to))
        auto_store.upsert_auto_run("weekly", request.period, d.section, status="finished", run_id=d.id, review_id=review.run_id,
                                   last_error=None, next_retry_at=None, db_path=server.DB)   # as the main tool's finish hook does

    running = lambda report_type, period, section: next(
        (d.id for d in server.DRAFTS.values() if d.state == "drafting" and d.section == section), None)
    deps = SimpleNamespace(db_path=server.DB, people_db=people, root=server.ROOT, snips_dir=server.SNIPS, send_email=send,
                           runs=SimpleNamespace(running_id=running, get=lambda run_id: SimpleNamespace(status="running")),
                           enqueue_run=enqueue,
                           worked_on=lambda slug, week: edited.state(server.DATA, slug, week.ending.isoformat())["final"] is not None)
    return AutoScheduler(deps, ingest_fn=functools.partial(inbox_ingest.ingest_week, people_db=people, on_word=server.word_from_mail))


def remind(server: Any, send: Any = None) -> None:
    """One email for each draft that left the tool and was neither approved nor sent back edited."""
    for d in edited.due(server.DATA, REMIND_AFTER_HOURS):
        review = server.latest_review(d["section"], d["week"])
        if review is None or review.decision:
            continue
        edited.reminded(server.DATA, d["section"], d["week"])   # first, so a mail server that fails half way never gets a second one out
        notify_draft_unsettled(accounts.users_db(), section_slug=d["section"], section_title=BY_SLUG[d["section"]].title,
                               period=review.period, how=d["how"], reads_inbox=server.reads_inbox(), to=d["email"], send_email=send)


def start(server: Any, stop: threading.Event) -> None:
    """Off unless CYTONN_AUTO_DRAFT_ENABLED=1, the old tool's own switch; needs sign-in, which holds the assignments."""
    if not (auto_enabled() and accounts.sign_in_on()):
        return
    scheduler = build(server)

    def loop() -> None:
        while True:
            try:
                scheduler.tick()
                remind(server)   # after the mailbox was read, so a version that just came in is not asked for
            except Exception as exc:  # noqa: BLE001 - the next look tries again
                log.warning("the automatic round failed: %s", type(exc).__name__)
            if stop.wait(poll_minutes() * 60):
                return

    threading.Thread(target=loop, daemon=True).start()
