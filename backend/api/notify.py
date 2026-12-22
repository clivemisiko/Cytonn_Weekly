from __future__ import annotations

import html as html_lib
import inspect
import logging
import os
import smtplib
from email.message import EmailMessage
from pathlib import Path
from typing import Any, Callable, Optional, Sequence, Union
from urllib.parse import quote

from cytonn_weekly import auto_store
from cytonn_weekly.common.run_events import review_counts
from cytonn_weekly.digital_payments.delivery import (CATCHER_PORT, CATCHER_SENDER, DEFAULT_SMTP_PORT, SMTP_TIMEOUT_SECONDS,
                                                     catcher_on)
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
        try:
            catcher = catcher_on(host)
        except ValueError as exc:
            log.warning("%s; skipping notification email", exc)
            return None
        raw_port = (os.environ.get("CYTONN_SMTP_PORT") or "").strip()
        if catcher:
            return {"mode": "plain", "host": host, "port": int(raw_port) if raw_port.isdigit() else CATCHER_PORT, "user": None,
                    "password": None, "sender": (os.environ.get("CYTONN_SMTP_FROM") or "").strip() or CATCHER_SENDER}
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
    html: Optional[str] = None,
    cc: Optional[list[str]] = None,
    in_reply_to: Optional[str] = None,
    attachments: Optional[list[Path]] = None,
) -> bool:
    """Send a notification email (plain text, with an optional HTML alternative); logs and returns False on missing config or failure.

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
    if html:
        msg.add_alternative(html, subtype="html")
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
                if cfg["mode"] != "plain":
                    smtp.starttls()
                if cfg["user"]:
                    smtp.login(str(cfg["user"]), str(cfg["password"]))
                smtp.send_message(msg, from_addr=str(cfg["sender"]), to_addrs=everyone)
        log.info("notification email sent to %s: %s", ", ".join(everyone), subject)
        return True
    except Exception:
        log.exception("failed to send notification email to %s: %s", ", ".join(everyone), subject)
        return False


_TONE_COLORS = {
    "teal": {"accent": "#006B5B", "bg": "#E8F4E0", "fg": "#006B5B", "border": "#B7DEC8"},
    "warn": {"accent": "#9A5B00", "bg": "#FFF4E0", "fg": "#9A5B00", "border": "#E9CFA0"},
    "error": {"accent": "#C0392B", "bg": "#FDECEA", "fg": "#C0392B", "border": "#F2C6C1"},
}


def _takes_param(sender: Callable, name: str) -> bool:
    try:
        params = inspect.signature(sender).parameters.values()
    except (TypeError, ValueError):
        return False
    return any(p.name == name or p.kind is inspect.Parameter.VAR_KEYWORD for p in params)


def _dispatch_email(
    sender: Optional[Callable],
    to_addrs: list[str],
    subject: str,
    body: str,
    *,
    html: Optional[str] = None,
    attachments: Optional[list[Path]] = None,
) -> bool:
    fn = sender or send_plain_email
    kwargs: dict[str, Any] = {}
    if html is not None and _takes_param(fn, "html"):
        kwargs["html"] = html
    if attachments and _takes_param(fn, "attachments"):
        kwargs["attachments"] = attachments
    return bool(fn(to_addrs, subject, body, **kwargs))


def render_email_html(
    *,
    eyebrow: str,
    heading: str,
    paragraphs: Sequence[str],
    period: str = "",
    tone: str = "teal",
    buttons: Sequence[tuple[str, str]] = (),
    counts: Optional[dict[str, int]] = None,
    callout: Optional[tuple[str, str, Sequence[str]]] = None,
    metrics: Sequence[tuple[str, str]] = (),
    attachment_name: Optional[str] = None,
    is_dev: bool = False,
) -> str:
    """Render an email body styled after the agentic assistant UI (buttons only, no raw URL links)."""
    esc = html_lib.escape
    palette = _TONE_COLORS.get(tone, _TONE_COLORS["teal"])

    period_pill = (
        f'<span style="background:#E8F4E0;color:#006B5B;border-radius:999px;padding:4px 10px;'
        f'font-family:Consolas,Menlo,monospace;font-size:11px;font-weight:700;white-space:nowrap;">'
        f'{esc(period)}</span>'
        if period else ""
    )

    dev_strip = (
        '<div style="background:#C0392B;color:#FFFFFF;padding:8px 16px;text-align:center;'
        'font-family:Consolas,Menlo,monospace;font-size:12px;font-weight:700;">'
        'DEV MODE DRAFT &middot; NOT FOR CIRCULATION</div>'
        if is_dev else ""
    )

    para_html = "".join(
        f'<p style="margin:{"0 0 10px" if i == 0 else "0" if i == 1 else "10px 0 0"};'
        f'font-size:{"15px" if i < 2 else "14px"};line-height:1.55;'
        f'color:{"#000000" if i < 2 else "#44474E"};">{esc(p)}</p>'
        for i, p in enumerate(paragraphs) if p
    )

    counts_html = ""
    if counts is not None:
        counts_html = (
            '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
            'style="margin:16px 0 0;border-collapse:separate;border-spacing:8px 0;"><tr>'
            f'<td style="width:33.3%;background:#E8F4E0;border-radius:10px;padding:10px 12px;">'
            f'<div style="font-size:11px;font-weight:700;letter-spacing:0.05em;text-transform:uppercase;color:#006B5B;">Clean</div>'
            f'<div style="margin-top:2px;font-family:Consolas,Menlo,monospace;font-size:20px;font-weight:700;color:#006B5B;">{int(counts.get("clean", 0))}</div></td>'
            f'<td style="width:33.3%;background:#FDECEA;border-left:4px solid #C0392B;border-radius:10px;padding:10px 12px;">'
            f'<div style="font-size:11px;font-weight:700;letter-spacing:0.05em;text-transform:uppercase;color:#C0392B;">Flagged</div>'
            f'<div style="margin-top:2px;font-family:Consolas,Menlo,monospace;font-size:20px;font-weight:700;color:#C0392B;">{int(counts.get("flagged", 0))}</div></td>'
            f'<td style="width:33.3%;background:#FFF4E0;border-radius:10px;padding:10px 12px;">'
            f'<div style="font-size:11px;font-weight:700;letter-spacing:0.05em;text-transform:uppercase;color:#9A5B00;">Not auto-verified</div>'
            f'<div style="margin-top:2px;font-family:Consolas,Menlo,monospace;font-size:20px;font-weight:700;color:#9A5B00;">{int(counts.get("not_auto_verified", 0))}</div></td>'
            '</tr></table>'
        )

    callout_html = ""
    if callout is not None:
        c_tone, c_label, c_items = callout
        cp = _TONE_COLORS.get(c_tone, _TONE_COLORS["teal"])
        items_html = "".join(
            f'<li style="margin:3px 0;word-break:break-word;">{esc(item)}</li>' for item in c_items
        )
        callout_html = (
            f'<div style="margin:16px 0 0;padding:12px 14px;border-radius:12px;background:{cp["bg"]};'
            f'border:1px solid {cp["border"]};border-left:4px solid {cp["accent"]};">'
            f'<div style="font-size:11px;font-weight:700;letter-spacing:0.06em;text-transform:uppercase;'
            f'color:{cp["fg"]};margin-bottom:6px;">{esc(c_label)}</div>'
            f'<ul style="margin:0;padding-left:18px;font-size:14px;line-height:1.5;color:#000000;">{items_html}</ul>'
            '</div>'
        )

    metrics_html = ""
    if metrics:
        rows = "".join(
            f'<tr><td style="padding:10px 14px;font-size:13px;color:#44474E;'
            f'{"border-top:1px solid #E6E6E6;" if idx else ""}">{esc(k)}</td>'
            f'<td style="padding:10px 14px;font-size:14px;font-weight:700;font-family:Consolas,Menlo,monospace;'
            f'color:#000000;text-align:right;{"border-top:1px solid #E6E6E6;" if idx else ""}">{esc(v)}</td></tr>'
            for idx, (k, v) in enumerate(metrics)
        )
        metrics_html = (
            '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
            f'style="margin:16px 0 0;border:1px solid #E6E6E6;border-radius:12px;border-collapse:collapse;background:#F3F3F3;">{rows}</table>'
        )

    buttons_html = ""
    if buttons:
        btns = []
        for idx, (label, url) in enumerate(buttons):
            if idx == 0:
                style = ("display:inline-block;background:#006B5B;color:#FFFFFF;text-decoration:none;"
                         "font-size:14px;font-weight:600;padding:11px 20px;border-radius:10px;margin:0 8px 8px 0;")
            else:
                style = ("display:inline-block;background:#E8F4E0;color:#006B5B;border:1px solid #B7DEC8;text-decoration:none;"
                         "font-size:14px;font-weight:600;padding:10px 18px;border-radius:10px;margin:0 8px 8px 0;")
            btns.append(f'<a href="{esc(url, quote=True)}" style="{style}">{esc(label)} &rarr;</a>')
        buttons_html = f'<div style="margin:20px 0 0;">{"".join(btns)}</div>'

    attachment_html = (
        '<div style="margin:14px 0 0;padding:10px 14px;background:#F3F3F3;border:1px solid #E6E6E6;'
        'border-radius:10px;font-size:13px;color:#000000;">'
        '<span style="font-weight:600;color:#44474E;">Attachment:</span> '
        f'<span style="font-family:Consolas,Menlo,monospace;">{esc(attachment_name)}</span></div>'
        if attachment_name else ""
    )

    return (
        '<!DOCTYPE html><html lang="en"><body style="margin:0;padding:0;background:#F3F3F3;'
        'font-family:\'Segoe UI\',Arial,Helvetica,sans-serif;color:#000000;">'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#F3F3F3;padding:24px 12px;">'
        '<tr><td align="center">'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
        f'style="max-width:560px;background:#FEFEFE;border:1px solid #E6E6E6;border-top:3px solid {palette["accent"]};'
        'border-radius:14px;overflow:hidden;text-align:left;">'
        '<tr><td style="background:#FEFEFE;border-bottom:1px solid #E6E6E6;padding:14px 22px;">'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>'
        '<td style="vertical-align:middle;">'
        '<span style="display:inline-block;width:28px;height:28px;line-height:28px;text-align:center;'
        'border-radius:999px;background:#006B5B;color:#FFFFFF;font-weight:700;font-size:13px;vertical-align:middle;">C</span>'
        '<span style="display:inline-block;vertical-align:middle;margin-left:10px;">'
        '<span style="display:block;font-size:15px;font-weight:700;color:#000000;line-height:1.15;">Cytonn Weekly</span>'
        '<span style="display:block;font-size:11px;color:#6B6E75;line-height:1.2;">Assistant</span>'
        '</span></td>'
        f'<td align="right" style="vertical-align:middle;">{period_pill}</td>'
        '</tr></table></td></tr>'
        f'{"<tr><td>" + dev_strip + "</td></tr>" if dev_strip else ""}'
        '<tr><td style="padding:22px;">'
        f'<div style="font-size:11px;font-weight:700;letter-spacing:0.06em;text-transform:uppercase;color:#6B6E75;">{esc(eyebrow)}</div>'
        f'<h2 style="margin:6px 0 16px;font-size:20px;line-height:1.3;font-weight:600;color:#006B5B;">{esc(heading)}</h2>'
        f'<div style="background:#F3F3F3;border:1px solid #E6E6E6;border-radius:14px;padding:16px 18px;">{para_html}</div>'
        f'{counts_html}{callout_html}{metrics_html}{buttons_html}{attachment_html}'
        '</td></tr>'
        '<tr><td style="background:#F3F3F3;border-top:1px solid #E6E6E6;padding:12px 22px;font-size:12px;color:#6B6E75;">'
        'Cytonn Weekly &middot; Automated Assistant'
        '</td></tr></table></td></tr></table></body></html>'
    )


def _greeting(recipients: list[dict[str, str]]) -> str:
    if len(recipients) == 1:
        return f"Dear {recipients[0]['name']},"
    return "Dear Team,"


def notify_section_finished(
    db_path: Optional[Union[Path, str]],
    *,
    section_slug: str,
    section_title: str,
    period: str,
    review: CoordinatorReview,
    is_dev: bool,
    send_email: Optional[SendEmailFn] = None,
    on_attachment: Optional[Callable[[Path, str], None]] = None,
) -> bool:
    """Email the section's assigned analyst that the draft is ready for review and approval.

    ``on_attachment(file, recipient)`` is called with the attached Word draft before it is sent."""
    recipients = auto_store.section_recipients(section_slug, db_path)
    if not recipients:
        log.warning("no users configured to notify for %s", section_slug)
        return False

    counts = review_counts(review)
    period_label = period or "Weekly"
    prefix = "[DEV MODE] " if is_dev else ""
    subject = f"{prefix}[Cytonn Weekly] Ready for Review: {section_title} ({period_label})"
    draft_file = _draft_attachment(section_slug, review, is_dev)
    if draft_file is not None and on_attachment is not None:
        try:
            on_attachment(draft_file, recipients[0]["email"])
        except Exception as exc:  # noqa: BLE001 - keeping track of the file never stops the email
            log.warning("the emailed draft was not recorded: %s", type(exc).__name__)
    review_url = _section_link(section_slug)
    greeting = _greeting(recipients)

    lead = f"The automated draft for {section_title} ({period_label}) is complete and awaiting your review."
    if draft_file is not None:
        tail = "The Word draft is attached. It is not approved yet: please review and approve it in the app."
    else:
        tail = "Please review the items and complete approval in the app."

    lines = [greeting, "", lead, ""]
    if is_dev:
        lines.extend(["NOTE: Generated in DEV MODE (local model) — not for publication or circulation.", ""])
    lines.extend([
        f"Check summary: {counts['clean']} clean, {counts['flagged']} flagged, "
        f"{counts['not_auto_verified']} not auto-verified.",
        "",
        tail,
        "",
        f"Review and approve:\n{review_url}",
        "",
        "-- Cytonn Weekly",
    ])
    html = render_email_html(
        eyebrow="READY FOR REVIEW",
        heading=f"{section_title} is ready for review",
        period=period_label,
        tone="teal",
        paragraphs=(greeting, lead, tail),
        counts=counts,
        buttons=((f"Review {section_title}", review_url),),
        attachment_name=draft_file.name if draft_file is not None else None,
        is_dev=is_dev,
    )
    return _dispatch_email(
        send_email, [r["email"] for r in recipients], subject, "\n".join(lines),
        html=html, attachments=[draft_file] if draft_file is not None else None,
    )


def _draft_attachment(section_slug: str, review: CoordinatorReview, is_dev: bool) -> Optional[Path]:
    """The Word draft to attach to the "ready" email: Digital Payments, flagged or not; never a dev draft."""
    if section_slug != "digital_payments" or is_dev:
        return None
    try:
        from cytonn_weekly.digital_payments import summary
        return summary.write_draft(review)
    except Exception as exc:  # noqa: BLE001 - a missing attachment never stops the email
        log.warning("could not write the Digital Payments draft file: %s", type(exc).__name__)
        return None


def notify_draft_unsettled(
    db_path: Optional[Union[Path, str]],
    *,
    section_slug: str,
    section_title: str,
    period: str,
    how: str,
    reads_inbox: bool,
    to: str = "",
    send_email: Optional[SendEmailFn] = None,
) -> bool:
    """The one reminder that a draft left the tool (``how``: downloaded or emailed) and nobody said which version is final.
    It goes to ``to``, who took the draft, or to the section's assigned analyst."""
    users = {u["email"].lower(): u for u in auto_store.list_users_for_notification(db_path)}
    recipients = [users[to.lower()]] if to.lower() in users else auto_store.section_recipients(section_slug, db_path)
    if not recipients:
        return False
    left = "downloaded" if how == "downloaded" else "emailed to you"
    greeting = _greeting(recipients)
    lead = f"The {section_title} draft ({period}) was {left}, but it is not approved and no edited version has come in."
    used = "If you used it as it is, open the section and choose Approve as is."
    edited = ("If you edited it, email your Word file to the team as usual. The tool picks it up from there." if reads_inbox
              else "If you edited it, open the section and send your version there.")
    last = "This is the only reminder for this section this week."
    url = _section_link(section_slug)
    html = render_email_html(eyebrow="WHICH VERSION IS FINAL?", heading=f"{section_title} is not settled yet", period=period, tone="warn",
                             paragraphs=(greeting, lead, used, edited, last), buttons=((f"Open {section_title}", url),))
    body = "\n\n".join([greeting, lead, used, edited, last, f"Open the section:\n{url}", "-- Cytonn Weekly"])
    return _dispatch_email(send_email, [r["email"] for r in recipients], f"[Cytonn Weekly] Which version is final? {section_title} ({period})", body, html=html)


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
    subject = f"[Cytonn Weekly] Auto-Draft Failed: {section_title} ({period_label})"
    section_url = _section_link(section_slug)
    greeting = _greeting(recipients)
    lead = f"The automated draft for {section_title} ({period_label}) failed after {attempts} attempt(s)."
    tail = "Please open the section in the app to inspect inputs or retry the draft."

    body = "\n".join([
        greeting, "", lead, "", f"Reason: {error_message}", "", tail, section_url, "", "-- Cytonn Weekly",
    ])
    html = render_email_html(
        eyebrow="AUTO-DRAFT FAILED",
        heading=f"{section_title} could not be drafted",
        period=period_label,
        tone="error",
        paragraphs=(greeting, lead, tail),
        callout=("error", "Failure detail", [error_message]),
        buttons=((f"Open {section_title}", section_url),),
    )
    return _dispatch_email(send_email, [r["email"] for r in recipients], subject, body, html=html)


def _by_recipient(slugs: Any, db_path: Optional[Union[Path, str]]) -> dict[str, tuple[dict[str, str], list[str]]]:
    """Each person who holds any of these sections (the assigned analyst; every analyst for a section nobody holds), with
    only their own sections. Nobody else is written to."""
    out: dict[str, tuple[dict[str, str], list[str]]] = {}
    for slug in slugs:
        for user in auto_store.section_recipients(slug, db_path):
            out.setdefault(user["email"].lower(), (user, []))[1].append(slug)
    return out


def notify_source_gaps(
    db_path: Optional[Union[Path, str]],
    *,
    period: str,
    gaps: dict[str, dict[str, object]],
    send_email: Optional[SendEmailFn] = None,
) -> bool:
    """Email each analyst which sources are still missing for their own sections.

    ``gaps`` maps a section slug to ``{"title": str, "missing": [str, ...]}``.
    """
    people = _by_recipient(gaps, db_path)
    if not people:
        log.warning("no users configured to notify about source gaps for %s", period)
        return False

    period_label = period or "Weekly"
    subject = f"[Cytonn Weekly] Missing Sources ({period_label})"
    sent = True
    for user, slugs in people.values():
        greeting = f"Dear {user['name']},"
        lead = f"As of the Saturday 18:00 check, the following sources for {period_label} have not been received:"
        tail = "Please upload the missing files in the app so drafting can finish ahead of Sunday 10:00 approval."
        target_url = _section_link(slugs[0]) if len(slugs) == 1 else app_base_url()
        btn_label = f"Open {gaps[slugs[0]]['title']}" if len(slugs) == 1 else "Open Assistant"

        lines = [greeting, "", lead, ""]
        callout_items: list[str] = []
        for slug in slugs:
            title = str(gaps[slug]["title"])
            lines.append(f"{title}:")
            for item in gaps[slug]["missing"]:  # type: ignore[union-attr]
                lines.append(f"  - {item}")
                callout_items.append(f"{title}: {item}" if len(slugs) > 1 else str(item))
        lines.extend(["", tail, target_url, "", "-- Cytonn Weekly"])

        callout_title = str(gaps[slugs[0]]["title"]) if len(slugs) == 1 else "Missing sources"
        html = render_email_html(
            eyebrow="MISSING SOURCES · SAT 18:00 CHECK",
            heading="Sources needed before drafting can finish",
            period=period_label,
            tone="error",
            paragraphs=(greeting, lead, tail),
            callout=("error", callout_title, callout_items),
            buttons=((btn_label, target_url),),
        )
        sent = _dispatch_email(send_email, [user["email"]], subject, "\n".join(lines), html=html) and sent
    return sent


def notify_drafts_late(
    db_path: Optional[Union[Path, str]],
    *,
    period: str,
    late: dict[str, dict[str, object]],
    send_email: Optional[SendEmailFn] = None,
) -> bool:
    """Email each analyst which of their own section drafts are not ready at the Saturday check.

    ``late`` maps a section slug to ``{"title": str, "status": str, "detail": str | None}``.
    """
    people = _by_recipient(late, db_path)
    if not people:
        log.warning("no users configured to notify about late drafts for %s", period)
        return False

    period_label = period or "Weekly"
    subject = f"[Cytonn Weekly] Drafts Pending ({period_label})"
    sent = True
    for user, slugs in people.values():
        greeting = f"Dear {user['name']},"
        lead = f"As of the Saturday 12:00 check, the following section drafts for {period_label} are not yet complete:"
        tail = "Please open the section in the app to verify the inputs or run the draft."
        target_url = _section_link(slugs[0]) if len(slugs) == 1 else app_base_url()
        btn_label = f"Open {late[slugs[0]]['title']}" if len(slugs) == 1 else "Open Assistant"

        lines = [greeting, "", lead, ""]
        items: list[str] = []
        for slug in slugs:
            info = late[slug]
            text = f"{info['title']}: {info['status']}"
            if info.get("detail"):
                text += f" ({info['detail']})"
            lines.append(f"  - {text}")
            items.append(text)
        lines.extend(["", tail, target_url, "", "-- Cytonn Weekly"])

        html = render_email_html(
            eyebrow="STATUS CHECK · SAT 12:00",
            heading="Section drafts not yet complete",
            period=period_label,
            tone="warn",
            paragraphs=(greeting, lead, tail),
            callout=("warn", "Pending sections", items),
            buttons=((btn_label, target_url),),
        )
        sent = _dispatch_email(send_email, [user["email"]], subject, "\n".join(lines), html=html) and sent
    return sent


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
    cost_usd = float(alert["cost_usd"])  # type: ignore[arg-type]
    multiple = float(alert["multiple"])  # type: ignore[arg-type]
    avg_usd = float(alert["baseline_average_usd"])  # type: ignore[arg-type]
    limit_usd = float(alert["limit_usd"])  # type: ignore[arg-type]
    baseline_runs = alert["baseline_runs"]

    subject = f"[Cytonn Weekly] Cost Alert: {section_title} ({period})"
    overview_url = f"{app_base_url()}/overview"
    greeting = "Dear Admins,"
    lead = (
        f"The {section_title} draft ({period}) cost USD {cost_usd:.4f}, "
        f"exceeding {multiple:g}x the baseline average of USD {avg_usd:.4f} across the first {baseline_runs} runs "
        f"(limit USD {limit_usd:.4f})."
    )
    tail = "Review the run details and usage in the app."
    body = "\n".join([greeting, "", lead, "", tail, overview_url, "", "-- Cytonn Weekly"])
    html = render_email_html(
        eyebrow="ADMIN ALERT · RUN COST",
        heading="Run cost exceeded baseline threshold",
        period=period,
        tone="warn",
        paragraphs=(greeting, lead, tail),
        metrics=(
            ("This run", f"USD {cost_usd:.4f}"),
            (f"Baseline avg ({baseline_runs} runs)", f"USD {avg_usd:.4f}"),
            (f"Alert limit ({multiple:g}x)", f"USD {limit_usd:.4f}"),
        ),
        buttons=(("Open Assistant", overview_url),),
    )
    return _dispatch_email(send_email, admins, subject, body, html=html)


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
    subject = f"[Cytonn Weekly] CBK Notice Alert: {kind_title} Results File Not Recognised"
    tbill_url = f"{app_base_url()}/tbill-notice"
    tbond_url = f"{app_base_url()}/tbond-notice"
    greeting = "Dear Admins,"
    lead = (
        f"The CBK monitor detected {len(urls)} new {kind_title} results file(s) that could not be matched to an auction, "
        "so no notice was generated:"
    )
    tail = "The filename or date format may have changed. Please review them on the notice pages in the app."
    body = "\n".join([
        greeting, "", lead, "", *[f"  - {u}" for u in urls], "", tail, f"{tbill_url}  and  {tbond_url}", "", "-- Cytonn Weekly",
    ])
    html = render_email_html(
        eyebrow="ADMIN ALERT · CBK WATCH",
        heading=f"CBK {kind_title.lower()} file not recognised",
        tone="error",
        paragraphs=(greeting, lead, tail),
        callout=("error", "Unrecognised file(s)", urls),
        buttons=(("Open T-Bond Notice", tbond_url), ("Open T-Bill Notice", tbill_url)),
    )
    return _dispatch_email(send_email, admins, subject, body, html=html)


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
    title, page, btn_label = (
        ("T-bond results", "tbond-notice", "Open T-Bond Notice")
        if kind == "tbond"
        else ("T-bill performance", "tbill-notice", "Open T-Bill Notice")
    )
    value_date = notice["value_date"]
    what = ", ".join(notice["bonds"]) if kind == "tbond" and notice.get("bonds") else f"value date {value_date}"
    subject = f"[Cytonn Weekly] Notice Ready: {title} — {what} (Value Date {value_date})"
    notice_url = f"{app_base_url()}/{page}?day={quote(value_date)}"
    greeting = _greeting(recipients)
    lead = f"CBK has published the {title.lower()} for value date {value_date}. The Word notice has been generated and is attached."
    tail = "You may also download the notice in the app."

    lines = [greeting, "", lead, ""]
    if warnings:
        lines.append("Check before distribution:")
        lines.extend(f"  - {w}" for w in warnings)
        lines.append("")
    lines.extend([f"{tail}\n{notice_url}", "", "-- Cytonn Weekly"])
    html = render_email_html(
        eyebrow="CBK AUCTION NOTICE",
        heading=f"{title} notice ready",
        period=f"Value date {value_date}",
        tone="teal",
        paragraphs=(greeting, lead, tail),
        callout=("warn", "Check before distribution", warnings) if warnings else None,
        buttons=((btn_label, notice_url),),
        attachment_name=docx_path.name,
    )
    return _dispatch_email(
        send_email, [r["email"] for r in recipients], subject, "\n".join(lines),
        html=html, attachments=[docx_path],
    )


def _section_link(slug: str) -> str:
    return f"{app_base_url()}/?section={slug}"


def notify_section_assigned(
    *,
    analyst: dict[str, str],
    section_title: str,
    slug: str,
    period: str,
    assigned_by: str,
    send_email: Optional[SendEmailFn] = None,
) -> bool:
    """Tell an analyst, as soon as a reviewer assigns them, which section is theirs, with a link to it."""
    label = period or "Weekly"
    subject = f"[Cytonn Weekly] Section Assigned: {section_title} ({label})"
    section_url = _section_link(slug)
    greeting = f"Dear {analyst['name']},"
    lead = f"{assigned_by} has assigned you {section_title} for {period or 'this week'}."
    tail = "Open the section in the app when ready."
    body = "\n".join([greeting, "", lead, "", tail, section_url, "", "-- Cytonn Weekly"])
    html = render_email_html(
        eyebrow="SECTION ASSIGNED",
        heading=f"{section_title} is assigned to you",
        period=label,
        tone="teal",
        paragraphs=(greeting, lead, tail),
        buttons=((f"Open {section_title}", section_url),),
    )
    return _dispatch_email(send_email, [analyst["email"]], subject, body, html=html)


def notify_section_request(
    *,
    analyst: dict[str, str],
    section_title: str,
    slug: str,
    period: str,
    reminder: bool,
    send_email: Optional[SendEmailFn] = None,
) -> bool:
    """The Friday reminder to draft a section, or a Saturday one while it still has no draft."""
    label = period or "this week"
    subject = (
        f"[Cytonn Weekly] Reminder: {section_title} Draft Pending ({label})"
        if reminder
        else f"[Cytonn Weekly] Action Required: Draft {section_title} ({label})"
    )
    section_url = _section_link(slug)
    greeting = f"Dear {analyst['name']},"
    lead = (
        f"The {section_title} draft for {label} has not yet been started."
        if reminder
        else f"{section_title} is ready to be drafted for {label}."
    )
    tail = "Please open the section in the app to proceed." if reminder else "Please open the section in the app to begin."
    body = "\n".join([greeting, "", lead, "", tail, section_url, "", "-- Cytonn Weekly"])
    html = render_email_html(
        eyebrow="DRAFT REMINDER" if reminder else "DRAFTING WINDOW OPEN",
        heading=f"{section_title} draft is still pending" if reminder else f"{section_title} is ready to draft",
        period=label,
        tone="warn" if reminder else "teal",
        paragraphs=(greeting, lead, tail),
        buttons=((f"Open {section_title}", section_url),),
    )
    return _dispatch_email(send_email, [analyst["email"]], subject, body, html=html)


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
    subject = f"[Cytonn Weekly] Action Required: Unassigned Sections ({label})"
    assign_url = f"{app_base_url()}/assignments"
    greeting = "Dear Team,"
    lead = f"The following sections for {label} currently have no analyst assigned:"
    tail = "Please assign them in the app so drafting and notifications can proceed on schedule."
    lines = [greeting, "", lead, "", *[f"  - {t}" for t in titles], "", tail, assign_url, "", "-- Cytonn Weekly"]
    html = render_email_html(
        eyebrow="ASSIGNMENTS REQUIRED",
        heading="Sections with no analyst assigned",
        period=label,
        tone="teal",
        paragraphs=(greeting, lead, tail),
        callout=("teal", "Unassigned", titles),
        buttons=(("Assign Sections", assign_url),),
    )
    return _dispatch_email(send_email, to, subject, "\n".join(lines), html=html)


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
    greeting = f"Dear {analyst['name']},"
    lead = f"{section_title} for {label} has been approved. The Word copy is attached."
    body = "\n".join([greeting, "", lead, "", "-- Cytonn Weekly"])
    html = render_email_html(
        eyebrow="SECTION APPROVED",
        heading=f"{section_title} approved",
        period=label,
        tone="teal",
        paragraphs=(greeting, lead),
        attachment_name=path.name,
    )
    return _dispatch_email(
        send_email, [analyst["email"]], f"[Cytonn Weekly] {section_title} Approved ({label})", body,
        html=html, attachments=[path],
    )
