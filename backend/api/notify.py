from __future__ import annotations

import inspect
import logging
import os
import smtplib
from email.message import EmailMessage
from pathlib import Path
from typing import Callable, Optional, Union
from urllib.parse import quote

from cytonn_weekly import auto_store
from cytonn_weekly.common.run_events import review_counts
from cytonn_weekly.digital_payments.delivery import DEFAULT_SMTP_PORT, SMTP_TIMEOUT_SECONDS
from cytonn_weekly.review.model import CoordinatorReview

log = logging.getLogger(__name__)

APP_BASE_URL_ENV = "CYTONN_APP_BASE_URL"
DEFAULT_APP_BASE_URL = "http://127.0.0.1:5173"

SendEmailFn = Callable[[list[str], str, str], bool]


def app_base_url() -> str:
    """Base URL of the web app for review links inside notification emails."""
    raw = (os.environ.get(APP_BASE_URL_ENV) or "").strip().rstrip("/")
    return raw or DEFAULT_APP_BASE_URL


def _smtp_config() -> Optional[dict[str, object]]:
    """Resolve SMTP settings from CYTONN_SMTP_HOST (STARTTLS) or CYTONN_SMTP_EMAIL (Gmail SSL)."""
    host = (os.environ.get("CYTONN_SMTP_HOST") or "").strip()
    if host:
        raw_port = (os.environ.get("CYTONN_SMTP_PORT") or "").strip()
        try:
            port = int(raw_port) if raw_port else DEFAULT_SMTP_PORT
        except ValueError:
            log.warning("invalid CYTONN_SMTP_PORT %r; skipping notification email", raw_port)
            return None
        user = (os.environ.get("CYTONN_SMTP_USER") or "").strip() or None
        password = os.environ.get("CYTONN_SMTP_PASSWORD") or None
        sender = (os.environ.get("CYTONN_SMTP_FROM") or "").strip() or user
        if not sender:
            log.warning("SMTP sender not configured; skipping notification email")
            return None
        if user and not password:
            log.warning("CYTONN_SMTP_USER is set without CYTONN_SMTP_PASSWORD; skipping notification email")
            return None
        return {"mode": "starttls", "host": host, "port": port, "user": user, "password": password, "sender": sender}

    gmail_sender = (os.environ.get("CYTONN_SMTP_EMAIL") or "").strip()
    gmail_password = (os.environ.get("CYTONN_SMTP_PASSWORD") or "").strip()
    if gmail_sender and gmail_password:
        return {"mode": "ssl", "host": "smtp.gmail.com", "port": 465, "user": gmail_sender, "password": gmail_password,
                "sender": gmail_sender}
    return None


def send_plain_email(
    to_addrs: list[str],
    subject: str,
    body: str,
    *,
    cc: Optional[list[str]] = None,
    in_reply_to: Optional[str] = None,
    attachments: Optional[list[Path]] = None,
) -> bool:
    """Send a plain-text notification email; logs and returns False on missing config or failure.

    With ``in_reply_to`` (a Message-ID) the mail joins that thread and is marked as automatic, so a mail robot never answers it.
    """
    recipients = [a.strip() for a in to_addrs if a and a.strip()]
    if not recipients:
        log.warning("no recipients for notification: %s", subject)
        return False
    cc_list = [a.strip() for a in (cc or []) if a and a.strip() and a.strip().lower() not in {r.lower() for r in recipients}]
    cfg = _smtp_config()
    if cfg is None:
        log.warning("SMTP not configured; skipping notification email: %s", subject)
        return False

    msg = EmailMessage()
    msg["From"] = str(cfg["sender"])
    msg["To"] = ", ".join(recipients)
    if cc_list:
        msg["Cc"] = ", ".join(cc_list)
    msg["Subject"] = subject
    if in_reply_to:
        msg["In-Reply-To"] = in_reply_to
        msg["References"] = in_reply_to
        msg["Auto-Submitted"] = "auto-replied"
    msg.set_content(body)
    for path in attachments or []:
        msg.add_attachment(Path(path).read_bytes(), maintype="application",
                           subtype="vnd.openxmlformats-officedocument.wordprocessingml.document", filename=Path(path).name)
    everyone = recipients + cc_list

    try:
        if cfg["mode"] == "ssl":
            with smtplib.SMTP_SSL(str(cfg["host"]), int(cfg["port"]), timeout=SMTP_TIMEOUT_SECONDS) as smtp:
                smtp.login(str(cfg["user"]), str(cfg["password"]))
                smtp.send_message(msg, from_addr=str(cfg["sender"]), to_addrs=everyone)
        else:
            with smtplib.SMTP(str(cfg["host"]), int(cfg["port"]), timeout=SMTP_TIMEOUT_SECONDS) as smtp:
                smtp.starttls()
                if cfg["user"]:
                    smtp.login(str(cfg["user"]), str(cfg["password"]))
                smtp.send_message(msg, from_addr=str(cfg["sender"]), to_addrs=everyone)
        log.info("notification email sent to %s: %s", ", ".join(everyone), subject)
        return True
    except Exception:
        log.exception("failed to send notification email to %s: %s", ", ".join(everyone), subject)
        return False


def _greeting(recipients: list[dict[str, str]]) -> str:
    if len(recipients) == 1:
        return f"Hi {recipients[0]['name']},"
    return "Hi team,"


def notify_section_finished(
    db_path: Optional[Union[Path, str]],
    *,
    section_slug: str,
    section_title: str,
    period: str,
    review: CoordinatorReview,
    is_dev: bool,
    send_email: Optional[SendEmailFn] = None,
) -> bool:
    """Email the section's assigned analyst that the draft is ready for review and approval."""
    recipients = auto_store.section_recipients(section_slug, db_path)
    if not recipients:
        log.warning("no users configured to notify for %s", section_slug)
        return False

    counts = review_counts(review)
    period_label = period or "Weekly"
    prefix = "[DEV MODE] " if is_dev else ""
    subject = f"{prefix}[Cytonn Weekly] {section_title} ready for review ({period_label})"
    draft_file = _draft_attachment(section_slug, review, counts, is_dev)
    review_url = f"{app_base_url()}/reviews/{review.run_id}"

    lines = [
        _greeting(recipients),
        "",
        f"The automated draft for {section_title} ({period_label}) has finished and is ready for your review and approval.",
        "",
    ]
    if is_dev:
        lines.append("NOTE: This draft was generated in DEV MODE (local model) and must not be circulated.")
        lines.append("")
    lines.extend([
        f"Check summary: {counts['clean']} clean, {counts['flagged']} flagged, "
        f"{counts['not_auto_verified']} not auto-verified.",
        "",
    ])
    if draft_file is not None:
        lines.extend(["The draft is attached as a Word file. It is not approved yet: check it, then approve it in the app.", ""])
    lines.extend([
        f"Review and approve here:\n{review_url}",
        "",
        "-- Cytonn Weekly",
    ])
    sender = send_email or send_plain_email
    to_addrs = [r["email"] for r in recipients]
    body = "\n".join(lines)
    if draft_file is not None and _takes_attachments(sender):
        return bool(sender(to_addrs, subject, body, attachments=[draft_file]))
    return bool(sender(to_addrs, subject, body))


def _takes_attachments(sender: Callable) -> bool:
    try:
        params = inspect.signature(sender).parameters.values()
    except (TypeError, ValueError):
        return False
    return any(p.name == "attachments" or p.kind is inspect.Parameter.VAR_KEYWORD for p in params)


def _draft_attachment(section_slug: str, review: CoordinatorReview, counts: dict, is_dev: bool) -> Optional[Path]:
    """The Word draft to attach to the "ready" email: Digital Payments only, with nothing flagged and not a dev draft."""
    if section_slug != "digital_payments" or is_dev or counts.get("flagged"):
        return None
    try:
        from cytonn_weekly.digital_payments import summary
        return summary.write_draft(review)
    except Exception as exc:  # noqa: BLE001 - a missing attachment never stops the email
        log.warning("could not write the Digital Payments draft file: %s", type(exc).__name__)
        return None


def notify_section_failed(
    db_path: Optional[Union[Path, str]],
    *,
    section_slug: str,
    section_title: str,
    period: str,
    error_message: str,
    attempts: int,
    send_email: Optional[SendEmailFn] = None,
) -> bool:
    """Email the section's assigned analyst when auto-drafting fails after all retries."""
    recipients = auto_store.section_recipients(section_slug, db_path)
    if not recipients:
        log.warning("no users configured to notify for failed %s", section_slug)
        return False

    period_label = period or "Weekly"
    subject = f"[Cytonn Weekly] {section_title} auto-draft failed ({period_label})"
    overview_url = f"{app_base_url()}/overview?report=weekly&period={quote(period)}" if period else f"{app_base_url()}/overview"

    body = "\n".join([
        _greeting(recipients),
        "",
        f"The automated draft for {section_title} ({period_label}) failed after {attempts} attempt(s).",
        "",
        f"Reason: {error_message}",
        "",
        f"Open the report overview to check inputs or start the draft manually:\n{overview_url}",
        "",
        "-- Cytonn Weekly",
    ])
    sender = send_email or send_plain_email
    return bool(sender([r["email"] for r in recipients], subject, body))


def notify_source_gaps(
    db_path: Optional[Union[Path, str]],
    *,
    period: str,
    gaps: dict[str, dict[str, object]],
    send_email: Optional[SendEmailFn] = None,
) -> bool:
    """Email the affected analysts and the admins which sources are still missing for the week.

    ``gaps`` maps a section slug to ``{"title": str, "missing": [str, ...]}``.
    """
    recipients: dict[str, dict[str, str]] = {}
    for slug in gaps:
        for user in auto_store.section_recipients(slug, db_path):
            recipients[user["email"].lower()] = user
    for user in auto_store.list_users_for_notification(db_path):
        if user["role"] == "admin":
            recipients[user["email"].lower()] = user
    if not recipients:
        log.warning("no users configured to notify about source gaps for %s", period)
        return False

    period_label = period or "Weekly"
    subject = f"[Cytonn Weekly] Sources still missing ({period_label})"
    overview_url = f"{app_base_url()}/overview?report=weekly&period={quote(period)}" if period else f"{app_base_url()}/overview"
    lines = [
        "Hi team,",
        "",
        f"These sources for {period_label} had still not arrived at the Saturday 18:00 check:",
        "",
    ]
    for info in gaps.values():
        lines.append(f"{info['title']}:")
        lines.extend(f"  - {item}" for item in info["missing"])  # type: ignore[union-attr]
    lines.extend([
        "",
        "Please send or upload them so the draft can finish before the Sunday 10:00 approval.",
        f"Open the report overview:\n{overview_url}",
        "",
        "-- Cytonn Weekly",
    ])
    sender = send_email or send_plain_email
    return bool(sender([u["email"] for u in recipients.values()], subject, "\n".join(lines)))


def notify_drafts_late(
    db_path: Optional[Union[Path, str]],
    *,
    period: str,
    late: dict[str, dict[str, object]],
    send_email: Optional[SendEmailFn] = None,
) -> bool:
    """Email the affected analysts and the admins which section drafts are not ready at the Saturday check.

    ``late`` maps a section slug to ``{"title": str, "status": str, "detail": str | None}``.
    """
    recipients: dict[str, dict[str, str]] = {}
    for slug in late:
        for user in auto_store.section_recipients(slug, db_path):
            recipients[user["email"].lower()] = user
    for user in auto_store.list_users_for_notification(db_path):
        if user["role"] == "admin":
            recipients[user["email"].lower()] = user
    if not recipients:
        log.warning("no users configured to notify about late drafts for %s", period)
        return False

    period_label = period or "Weekly"
    subject = f"[Cytonn Weekly] Drafts not ready ({period_label})"
    overview_url = f"{app_base_url()}/overview?report=weekly&period={quote(period)}" if period else f"{app_base_url()}/overview"
    lines = [
        "Hi team,",
        "",
        f"These drafts for {period_label} were not ready at the Saturday 12:00 check:",
        "",
    ]
    for info in late.values():
        line = f"  - {info['title']}: {info['status']}"
        if info.get("detail"):
            line += f" ({info['detail']})"
        lines.append(line)
    lines.extend([
        "",
        f"Open the report overview to check inputs or start a draft by hand:\n{overview_url}",
        "",
        "-- Cytonn Weekly",
    ])
    sender = send_email or send_plain_email
    return bool(sender([u["email"] for u in recipients.values()], subject, "\n".join(lines)))
  
def notify_cost_alert(
    db_path: Optional[Union[Path, str]],
    *,
    alert: dict[str, object],
    section_title: str,
    send_email: Optional[SendEmailFn] = None,
) -> bool:
    """Email the admins that one draft cost more than the alert multiple times the first runs' average."""
    admins = [u["email"] for u in auto_store.list_users_for_notification(db_path) if u["role"] == "admin"]
    if not admins:
        log.warning("no admins to notify about a run cost alert")
        return False
    period = str(alert.get("period") or "") or "Weekly"
    subject = f"[Cytonn Weekly] Run cost alert: {section_title} ({period})"
    body = "\n".join([
        "Hi,",
        "",
        f"The draft of {section_title} ({period}) cost USD {float(alert['cost_usd']):.4f}.",  # type: ignore[arg-type]
        f"That is over {float(alert['multiple']):g} times the average of the first {alert['baseline_runs']} runs "
        f"(USD {float(alert['baseline_average_usd']):.4f}; limit USD {float(alert['limit_usd']):.4f}).",  # type: ignore[arg-type]
        "",
        f"Open the report overview:\n{app_base_url()}/overview",
        "",
        "-- Cytonn Weekly",
    ])
    sender = send_email or send_plain_email
    return bool(sender(admins, subject, body))

def notify_unplaced_results(
    db_path: Optional[Union[Path, str]],
    *,
    kind_title: str,
    urls: list[str],
    send_email: Optional[SendEmailFn] = None,
) -> bool:
    """Email the admins that CBK listed results files the watcher could not match to an auction it knows."""
    admins = [u["email"] for u in auto_store.list_users_for_notification(db_path) if u["role"] == "admin"]
    if not admins:
        log.warning("no admins to notify about unplaced %s files", kind_title)
        return False
    body = "\n".join([
        "Hi,",
        "",
        f"CBK has listed {len(urls)} new {kind_title} results file(s) that the automatic watch could not place, "
        "so no notice was made or emailed for them:",
        "",
        *[f"  - {u}" for u in urls],
        "",
        "The file's name or date may have changed. Check them by hand on the notice page:",
        f"{app_base_url()}/tbill-notice  and  {app_base_url()}/tbond-notice",
        "",
        "-- Cytonn Weekly",
    ])
    sender = send_email or send_plain_email
    return bool(sender(admins, f"[Cytonn Weekly] CBK {kind_title} results file not recognised", body))


def notify_auction_notice(
    db_path: Optional[Union[Path, str]],
    *,
    kind: str,
    notice: dict,
    docx_path: Path,
    warnings: Optional[list[str]] = None,
    send_email: Optional[SendEmailFn] = None,
) -> bool:
    """Tell the Fixed Income analyst that a T-bond or T-bill notice is ready, with the Word file attached and a link to the page."""
    recipients = auto_store.section_recipients("fixed_income", db_path)
    if not recipients:
        log.warning("no recipient for the %s notice of %s", kind, notice.get("value_date"))
        return False
    title, page = ("T-bond results", "tbond-notice") if kind == "tbond" else ("T-bill performance", "tbill-notice")
    value_date = notice["value_date"]
    what = ", ".join(notice["bonds"]) if kind == "tbond" and notice.get("bonds") else f"value date {value_date}"
    subject = f"[Cytonn Weekly] {title} notice ready: {what} (value date {value_date})"
    lines = [_greeting(recipients), "", f"CBK has published the {title.lower()} for value date {value_date}, and the Word notice is drafted and attached.", ""]
    if warnings:
        lines.append("Please check before it goes out:")
        lines.extend(f"  - {w}" for w in warnings)
        lines.append("")
    lines.append(f"It can also be downloaded in the app: {app_base_url()}/{page}?day={quote(value_date)}")
    lines.extend(["", "-- Cytonn Weekly"])
    to = [r["email"] for r in recipients]
    if send_email is not None:
        return bool(send_email(to, subject, "\n".join(lines)))
    return send_plain_email(to, subject, "\n".join(lines), attachments=[docx_path])


def notify_section_assigned(
    *,
    analyst: dict[str, str],
    section_title: str,
    required: list[str],
    writes_own: bool = False,
    period: str,
    intake_address: str,
    assigned_by: str,
    send_email: Optional[SendEmailFn] = None,
) -> bool:
    """Tell an analyst, as soon as a reviewer assigns them, which section is theirs and which files it needs."""
    subject = f"[Cytonn Weekly] You are assigned {section_title} ({period or 'Weekly'})"
    lines = [f"Hi {analyst['name']},", "", f"{assigned_by} has assigned you the {section_title} section for {period or 'this week'}.", ""]
    if required:
        lines.append("Please send these files:")
        lines.extend(f"  - {item}" for item in required)
        lines.append("")
        if intake_address:
            lines.append(f"Email them, attachments included, to {intake_address}. The draft starts as soon as they arrive.")
        else:
            lines.append("Upload them in the app. The draft starts as soon as they arrive.")
    elif writes_own:
        lines.append(f"You write this section yourself; the tool only gathers research notes for you. Open the app to see them: {app_base_url()}/overview")
    else:
        lines.append("You need not send any files: the tool fetches this section's sources and drafts it. You will be emailed when the draft is ready to review.")
    lines.extend(["", "-- Cytonn Weekly"])
    sender = send_email or send_plain_email
    return bool(sender([analyst["email"]], subject, "\n".join(lines)))


def notify_section_request(
    *,
    analyst: dict[str, str],
    section_title: str,
    missing: list[str],
    period: str,
    intake_address: str,
    reminder: bool,
    send_email: Optional[SendEmailFn] = None,
) -> bool:
    """The Friday request, or a Saturday reminder, to an analyst whose section still lacks files."""
    label = period or "this week"
    subject = f"[Cytonn Weekly] {'Reminder: ' if reminder else ''}files needed for {section_title} ({label})"
    lines = [f"Hi {analyst['name']},", "", f"{section_title} for {label} is still waiting for:" if reminder
             else f"Please send the files for {section_title} for {label}:", ""]
    lines.extend(f"  - {item}" for item in missing)
    lines.append("")
    lines.append(f"Email them, attachments included, to {intake_address}." if intake_address else "Upload them in the app.")
    lines.extend(["The draft starts as soon as they all arrive.", "", "-- Cytonn Weekly"])
    sender = send_email or send_plain_email
    return bool(sender([analyst["email"]], subject, "\n".join(lines)))


def notify_unassigned_sections(
    db_path: Optional[Union[Path, str]],
    *,
    period: str,
    titles: list[str],
    send_email: Optional[SendEmailFn] = None,
) -> bool:
    """Ask the reviewers (the admins when there are none) to assign the sections nobody has."""
    users = auto_store.list_users_for_notification(db_path)
    to = [u["email"] for u in users if u["role"] == "reviewer"] or [u["email"] for u in users if u["role"] == "admin"]
    if not to:
        log.warning("no reviewer or admin to ask to assign sections for %s", period)
        return False
    label = period or "this week"
    lines = ["Hi,", "", f"These sections have no analyst assigned for {label}:", ""]
    lines.extend(f"  - {t}" for t in titles)
    lines.extend(["", f"Please assign them: {app_base_url()}/assignments", "", "-- Cytonn Weekly"])
    sender = send_email or send_plain_email
    return bool(sender(to, f"[Cytonn Weekly] Please assign sections ({label})", "\n".join(lines)))


def notify_section_approved(
    *,
    analyst: dict[str, str],
    section_title: str,
    period: str,
    path: Path,
    send_email: Optional[Callable[..., bool]] = None,
) -> bool:
    """Send the analyst their approved section as a Word file."""
    label = period or "this week"
    body = "\n".join([
        f"Hi {analyst['name']},", "",
        f"{section_title} for {label} is approved. The section is attached as a Word file.", "",
        "-- Cytonn Weekly",
    ])
    sender = send_email or send_plain_email
    return bool(sender([analyst["email"]], f"[Cytonn Weekly] {section_title} approved ({label})", body, attachments=[path]))
