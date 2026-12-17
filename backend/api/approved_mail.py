from __future__ import annotations

import logging
import threading

from cytonn_weekly import auto_store
from cytonn_weekly.report_sections import BY_SLUG, section_slug
from cytonn_weekly.report_types import WEEKLY
from cytonn_weekly.review.model import CoordinatorReview
from cytonn_weekly.weekly import export as weekly_export

from api.notify import notify_section_approved
from api.serialize import is_dev_draft

log = logging.getLogger(__name__)


def email_approved_section(d, review: CoordinatorReview) -> bool:
    """Email an approved weekly section's Word file to the analyst assigned to it.  A dev-mode draft, Focus (which the
    analyst writes) and a section nobody is assigned to are never sent.  True when an email went out."""
    if review.decision != "approved" or review.report_type != WEEKLY:
        return False
    slug = section_slug(review)
    spec = BY_SLUG.get(slug)
    if spec is None or spec.needs_topic or is_dev_draft(review):
        return False
    people = d.people_db if hasattr(d, "people_db") else d.db_path
    assigned = {a["slug"]: (a["current_analyst"] or "").lower() for a in auto_store.list_assignments(people)}.get(slug)
    users = {u["email"].lower(): u for u in auto_store.list_users_for_notification(people)}
    analyst = users.get(assigned or "")
    if analyst is None:
        log.info("approved %s for %s has no assigned analyst; no email sent", slug, review.period)
        return False
    path = weekly_export.write_weekly_report(d.db_path, review.period, d.export_root, charts_root=d.charts_root,
                                             inputs_root=d.root, section=slug)
    return notify_section_approved(analyst=analyst, section_title=spec.title, period=review.period, path=path,
                                   send_email=d.send_email)


def email_approved_section_later(d, review: CoordinatorReview) -> threading.Thread:
    """The same in a thread, so approving does not wait on the export and the mail server."""
    def work() -> None:
        try:
            email_approved_section(d, review)
        except Exception as exc:  # noqa: BLE001 - a mail glitch never undoes an approval
            log.warning("approved-section email for review %s failed: %s", review.run_id, type(exc).__name__)
    thread = threading.Thread(target=work, name=f"approved-mail-{review.run_id}", daemon=True)
    thread.start()
    return thread
