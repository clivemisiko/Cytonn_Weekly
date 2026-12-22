from __future__ import annotations

import email
import hashlib
import imaplib
import json
import logging
import os
import re
from datetime import datetime, timedelta, timezone
from email.header import decode_header
from email.message import Message
from email.utils import parseaddr, parsedate_to_datetime
from pathlib import Path
from typing import Any, Callable, Optional

from cytonn_weekly import auto_store
from cytonn_weekly.common import atomic
from cytonn_weekly.real_estate import snips as snip_store
from cytonn_weekly.weekly import inputs as weekly_inputs
from cytonn_weekly.weekly.week import Week

log = logging.getLogger(__name__)

IMAP_HOST_ENV = "CYTONN_INGEST_IMAP_HOST"
IMAP_PORT_ENV = "CYTONN_INGEST_IMAP_PORT"
INGEST_EMAIL_ENV = "CYTONN_INGEST_EMAIL"
INGEST_PASSWORD_ENV = "CYTONN_INGEST_PASSWORD"
INGEST_MAILBOX_ENV = "CYTONN_INGEST_MAILBOX"
ALLOWED_SENDERS_ENV = "CYTONN_INGEST_ALLOWED_SENDERS"
REPLY_ENV = "CYTONN_INGEST_REPLY"
REPLY_MAX_AGE_HOURS_ENV = "CYTONN_INGEST_REPLY_MAX_AGE_HOURS"
DEFAULT_REPLY_MAX_AGE_HOURS = 48

DEFAULT_IMAP_HOST = "imap.gmail.com"
DEFAULT_IMAP_PORT = 993
DEFAULT_MAILBOX = "INBOX"
IMAP_TIMEOUT_SECONDS = 30

_XLSX_SLOTS = (weekly_inputs.EQUITIES_WORKBOOK, weekly_inputs.FI_WORKBOOK, weekly_inputs.DP_WORKBOOK)
_PDF_SLOTS = (weekly_inputs.KCB_DAILY, weekly_inputs.CBK_BULLETIN, weekly_inputs.NSE_YIELD_CURVE)


_SECTOR_WORDS = (
    ("hospitality", re.compile(r"hospitality|tourism", re.I)),
    ("residential", re.compile(r"residential|housing", re.I)),
    ("land", re.compile(r"\bland\b", re.I)),
    ("industry", re.compile(r"industry", re.I)),
    ("mixed_use", re.compile(r"mixed[\s_-]*use", re.I)),
    ("infrastructure", re.compile(r"infrastructure", re.I)),
)


def snip_sector(*texts: str) -> Optional[str]:
    """The one Real Estate sector named in the first of ``texts`` that names any (the file name, then the subject).

    Two different sectors in one text name none, so a snip is never filed on a guess.
    """
    for text in texts:
        found = {slug for slug, pattern in _SECTOR_WORDS if pattern.search(text or "")}
        if len(found) == 1:
            return found.pop()
        if len(found) > 1:
            return None
    return None


def reply_enabled() -> bool:
    return (os.environ.get(REPLY_ENV) or "").strip() == "1"


def _too_old_to_answer(msg: Message, now: Optional[datetime] = None) -> bool:
    """True when the message's Date is older than the reply window: a mailbox that already holds weeks of mail is never answered back."""
    raw = (msg.get("Date") or "").strip()
    if not raw:
        return False
    try:
        sent = parsedate_to_datetime(raw)
    except (TypeError, ValueError):
        return True
    if sent.tzinfo is None:
        sent = sent.replace(tzinfo=timezone.utc)
    try:
        hours = float((os.environ.get(REPLY_MAX_AGE_HOURS_ENV) or "").strip() or DEFAULT_REPLY_MAX_AGE_HOURS)
    except ValueError:
        hours = DEFAULT_REPLY_MAX_AGE_HOURS
    return (now or datetime.now(timezone.utc)) - sent > timedelta(hours=hours)


def _sent_at(msg: Message) -> Optional[datetime]:
    try:
        sent = parsedate_to_datetime((msg.get("Date") or "").strip())
    except (TypeError, ValueError):
        return None
    return sent if sent.tzinfo else sent.replace(tzinfo=timezone.utc)


def _sections_for(entry: dict[str, Any]) -> tuple[str, ...]:
    if entry["slot"] == "final":
        return (entry["section"],)
    if entry["slot"] == "snip":
        return ("real_estate",)
    return weekly_inputs.BY_SLUG[entry["slot"]].sections


def _filed_label(entry: dict[str, Any]) -> str:
    if entry["slot"] == "final":
        return f"{entry['title']}, final version: {entry['stored_name']}"
    title = weekly_inputs.BY_SLUG[entry["slot"]].title if entry["slot"] != "snip" else f"Real Estate snip ({snip_store.LABELS[entry['sector']]})"
    return f"{title}: {entry['stored_name']}"


def _receipt(week: Week, subject: str, filed: list[dict[str, Any]], unplaced: list[str], unused: list[str]) -> str:
    lines = ["Hi,", "", f"Your email \"{subject}\" reached the weekly report intake for the week ending {week.ending.isoformat()}.", ""]
    if filed:
        lines.append("Filed:")
        lines.extend(f"  - {_filed_label(entry)}" for entry in filed)
        lines.append("")
    if unplaced:
        lines.append("Not filed, no Real Estate sector named in the file name or the subject:")
        lines.extend(f"  - {name}" for name in unplaced)
        lines.append("  Send it again with one of these in the file name or subject: "
                     + ", ".join(label for _, label in snip_store.SECTORS) + ".")
        lines.append("")
    if unused:
        lines.append("Not used, because it is not this week's file or it was already received:")
        lines.extend(f"  - {name}" for name in unused)
        lines.append("")
    lines.extend(["-- Cytonn Weekly (automatic reply)"])
    return "\n".join(lines)


def _receipt_html(week: Week, subject: str, filed: list[dict[str, Any]], unplaced: list[str], unused: list[str]) -> str:
    """The same receipt in the design of the other emails."""
    from api import notify

    notes = []
    if unplaced:
        notes.append("Files marked \"Not filed\" name no Real Estate sector in the file name or the subject. Send them again with "
                     "one of these in either: " + ", ".join(label for _, label in snip_store.SECTORS) + ".")
    if unused:
        notes.append("Files marked \"Not used\" are not this week's file or were already received.")
    return notify.render_email_html(
        eyebrow="FILES RECEIVED",
        heading="Your email reached the weekly report",
        period=f"Week ending {week.ending.isoformat()}",
        tone="warn" if unplaced or unused else "teal",
        paragraphs=("Hi,", f"Your email \"{subject}\" reached the weekly report intake for the week ending {week.ending.isoformat()}.",
                    *notes, "This is an automatic reply."),
        callout=("warn" if unplaced or unused else "teal", "Your files",
                 [*(f"Filed: {_filed_label(entry)}" for entry in filed), *(f"Not filed: {name}" for name in unplaced),
                  *(f"Not used: {name}" for name in unused)]),
    )


def _reply_to_sender(
    week: Week,
    msg: Message,
    subject: str,
    filed: list[dict[str, Any]],
    unplaced: list[str],
    unused: list[str],
    *,
    db_path: Optional[Path],
    send_reply: Callable[..., bool],
) -> None:
    _, sender = parseaddr(msg.get("From", ""))
    if not sender or not (filed or unplaced or unused) or _too_old_to_answer(msg):
        return
    if any(token in (msg.get("Auto-Submitted") or "").lower() for token in ("auto-replied", "auto-generated")) \
            or (msg.get("Precedence") or "").lower() in ("bulk", "list", "junk"):
        return
    slugs = {slug for entry in filed for slug in _sections_for(entry)}
    assigned = {row["slug"]: row["current_analyst"] for row in auto_store.list_assignments(db_path)}
    cc = sorted({assigned[slug] for slug in slugs if assigned.get(slug)} - {sender.lower()})
    send_reply([sender], f"Re: {subject}" if subject else "Re: weekly inputs", _receipt(week, subject, filed, unplaced, unused),
               html=_receipt_html(week, subject, filed, unplaced, unused),
               cc=cc, in_reply_to=" ".join((msg.get("Message-ID") or "").split()) or None)


def intake_address() -> str:
    return (os.environ.get(INGEST_EMAIL_ENV) or "").strip()


def ingest_configured() -> bool:
    return bool(
        (os.environ.get(INGEST_EMAIL_ENV) or "").strip()
        and (os.environ.get(INGEST_PASSWORD_ENV) or "").strip()
    )


def _ingest_settings() -> Optional[dict[str, Any]]:
    user = (os.environ.get(INGEST_EMAIL_ENV) or "").strip()
    password = (os.environ.get(INGEST_PASSWORD_ENV) or "").strip()
    if not user or not password:
        return None
    host = (os.environ.get(IMAP_HOST_ENV) or "").strip() or DEFAULT_IMAP_HOST
    raw_port = (os.environ.get(IMAP_PORT_ENV) or "").strip()
    try:
        port = int(raw_port) if raw_port else DEFAULT_IMAP_PORT
    except ValueError:
        log.warning("%s=%r is not a number; using %d", IMAP_PORT_ENV, raw_port, DEFAULT_IMAP_PORT)
        port = DEFAULT_IMAP_PORT
    mailbox = (os.environ.get(INGEST_MAILBOX_ENV) or "").strip() or DEFAULT_MAILBOX
    allowed = [
        item.strip().lower()
        for item in (os.environ.get(ALLOWED_SENDERS_ENV) or "").split(",")
        if item.strip()
    ]
    return {
        "host": host,
        "port": port,
        "user": user,
        "password": password,
        "mailbox": mailbox,
        "allowed": allowed,
    }


def _sender_allowed(sender_header: str, allowed: list[str]) -> bool:
    if not allowed:
        return True
    _, addr = parseaddr(sender_header or "")
    addr = addr.strip().lower()
    if not addr:
        return False
    for rule in allowed:
        if rule.startswith("@"):
            if addr.endswith(rule):
                return True
        elif addr == rule:
            return True
    return False


def _decode_header_text(raw: str) -> str:
    if not raw:
        return ""
    chunks = []
    for text, charset in decode_header(raw):
        if isinstance(text, bytes):
            chunks.append(text.decode(charset or "utf-8", errors="replace"))
        else:
            chunks.append(text)
    return " ".join("".join(chunks).split())


def _decode_filename(part: Message) -> str:
    raw = part.get_filename() or ""
    if not raw:
        return ""
    chunks = []
    for text, charset in decode_header(raw):
        if isinstance(text, bytes):
            chunks.append(text.decode(charset or "utf-8", errors="replace"))
        else:
            chunks.append(text)
    return "".join(chunks).strip()


def _ingested_path(week: Week, root: Optional[Path]) -> Path:
    return weekly_inputs.week_dir(week, root) / "ingested.json"


@atomic.locked
def _load_ingested(week: Week, root: Optional[Path]) -> dict[str, list[str]]:
    path = _ingested_path(week, root)
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return {str(k): list(v) for k, v in data.items() if isinstance(v, list)}
    except (ValueError, TypeError):
        return {}


@atomic.locked
def _save_ingested(week: Week, root: Optional[Path], state: dict[str, list[str]]) -> None:
    atomic.write_atomic(_ingested_path(week, root), json.dumps(state, indent=1, sort_keys=True))


def _store_snip(
    week: Week,
    data: bytes,
    filename: str,
    subject: str,
    *,
    snips_root: Optional[Path],
    unplaced: list[str],
) -> Optional[dict[str, Any]]:
    sector = snip_sector(filename, subject)
    if sector is None:
        unplaced.append(filename or "image")
        return None
    try:
        entry = snip_store.add(week.ending, sector, filename, data, snips_root)
    except snip_store.SnipError as exc:
        log.info("emailed snip %s not stored: %s", filename or "image", exc)
        return None
    return {"slot": "snip", "stored_name": f"{entry['hash'][:8]}.{entry['ext']}", "read_date": "", "sector": sector}


def _store_attachment(
    week: Week,
    data: bytes,
    filename: str,
    *,
    root: Optional[Path],
    db_path: Optional[Path],
    subject: str = "",
    snips_root: Optional[Path] = None,
    unplaced: Optional[list[str]] = None,
) -> Optional[dict[str, Any]]:
    """Identify an email attachment by its bytes and store it if it matches a slot for ``week``, or as a Real Estate snip."""
    if not data:
        return None
    if snip_store.image_type(data) is not None:
        return _store_snip(week, data, filename, subject, snips_root=snips_root,
                           unplaced=unplaced if unplaced is not None else [])
    if len(data) > weekly_inputs.MAX_BYTES:
        return None
    if data.startswith(weekly_inputs.XLSX_MAGIC):
        candidates = _XLSX_SLOTS
    elif data.startswith(weekly_inputs.PDF_MAGIC):
        candidates = _PDF_SLOTS
    else:
        return None

    manifest = weekly_inputs.read_manifest(week, root)
    existing_hashes = {e.get("sha256") for e in manifest.values()}
    digest = hashlib.sha256(data).hexdigest()

    for slug in candidates:
        slot = weekly_inputs.BY_SLUG[slug]
        try:
            found = weekly_inputs.identify(slot, data, week)
        except weekly_inputs.InputError:
            continue
        if not found["matches"]:
            continue
        if digest in existing_hashes and found["stored_name"] in manifest:
            return None
        entry = weekly_inputs.store(week, slug, data, filename, root, db_path=db_path, from_mailbox=True)
        weekly_inputs.warm_in_background([week], root, (slug,))
        return entry
    return None


def _default_imap(host: str, port: int) -> imaplib.IMAP4_SSL:
    return imaplib.IMAP4_SSL(host, port, timeout=IMAP_TIMEOUT_SECONDS)


def ingest_week(
    week: Week,
    *,
    inputs_root: Optional[Path] = None,
    db_path: Optional[Path] = None,
    imap_factory: Optional[Callable[[str, int], Any]] = None,
    snips_root: Optional[Path] = None,
    send_reply: Optional[Callable[..., bool]] = None,
    people_db: Any = ...,
    on_word: Optional[Callable[..., Optional[dict[str, Any]]]] = None,
) -> dict[str, Any]:
    """Poll the configured Google Workspace/IMAP mailbox for KCB PDFs and workbooks matching ``week``.

    ``on_word(data, filename, sender, sent)`` is offered each Word file from an allowed sender and returns an entry when it keeps
    it; it is not called while there is no sender list, because then anyone could replace a section's final."""
    cfg = _ingest_settings()
    if cfg is None:
        return {"enabled": False, "checked_messages": 0, "stored": []}

    since_date = (week.monday - timedelta(days=1)).strftime("%d-%b-%Y")
    state = _load_ingested(week, inputs_root)
    stored: list[dict[str, Any]] = []
    unplaced: list[str] = []
    checked = 0

    if send_reply is None and reply_enabled() and cfg["allowed"]:
        from api import notify

        send_reply = notify.send_plain_email
    if not cfg["allowed"]:
        send_reply = None   # with no sender list, anyone could make the intake send mail

    client_factory = imap_factory or _default_imap
    client = None
    try:
        client = client_factory(cfg["host"], cfg["port"])
        client.login(cfg["user"], cfg["password"])
        status, _ = client.select(cfg["mailbox"], readonly=True)
        if status != "OK":
            log.warning("inbox select %s failed: %s", cfg["mailbox"], status)
            return {"enabled": True, "checked_messages": 0, "stored": [], "unplaced": []}

        status, msg_nums = client.search(None, "SINCE", since_date)
        if status != "OK" or not msg_nums or not msg_nums[0]:
            return {"enabled": True, "checked_messages": 0, "stored": [], "unplaced": []}

        for num in msg_nums[0].split():
            checked += 1
            hdr_status, hdr_parts = client.fetch(num, "(BODY.PEEK[HEADER.FIELDS (MESSAGE-ID FROM)])")
            if hdr_status == "OK" and hdr_parts:
                hdr_bytes = next((item[1] for item in hdr_parts if isinstance(item, tuple) and len(item) >= 2), b"")
                hdr_msg = email.message_from_bytes(hdr_bytes)
                msg_key = (hdr_msg.get("Message-ID") or f"seq:{num.decode(errors='ignore')}").strip()
                if msg_key in state:
                    continue
                if not _sender_allowed(hdr_msg.get("From", ""), cfg["allowed"]):
                    state[msg_key] = []
                    continue
            else:
                msg_key = f"seq:{num.decode(errors='ignore')}"
                if msg_key in state:
                    continue

            fetch_status, parts = client.fetch(num, "(RFC822)")
            if fetch_status != "OK" or not parts:
                continue
            raw_bytes = next((item[1] for item in parts if isinstance(item, tuple) and len(item) >= 2), None)
            if not raw_bytes:
                continue
            msg = email.message_from_bytes(raw_bytes)
            msg_key = (msg.get("Message-ID") or msg_key).strip()
            if msg_key in state:
                continue
            if not _sender_allowed(msg.get("From", ""), cfg["allowed"]):
                state[msg_key] = []
                continue

            subject = _decode_header_text(msg.get("Subject", ""))
            saved_names: list[str] = []
            msg_filed: list[dict[str, Any]] = []
            msg_unplaced: list[str] = []
            msg_unused: list[str] = []
            retry = False
            for part in msg.walk():
                if part.is_multipart():
                    continue
                payload = part.get_payload(decode=True)
                if not payload:
                    continue
                filename = _decode_filename(part)
                if on_word is not None and filename.lower().endswith(".docx"):
                    try:
                        entry = on_word(payload, filename, _decode_header_text(msg.get("From", "")), _sent_at(msg)) if cfg["allowed"] else None
                    except Exception as exc:  # noqa: BLE001 - one file never stops the intake, and the message is read again next time
                        log.warning("emailed Word file not read: %s", type(exc).__name__)
                        retry = True
                        continue
                    if entry is not None:
                        saved_names.append(entry["stored_name"])
                        stored.append(entry)
                        msg_filed.append(entry)
                    continue   # any other Word file is the team's own business: not filed, and not answered about
                entry = _store_attachment(week, payload, filename, root=inputs_root, db_path=db_path, subject=subject,
                                          snips_root=snips_root, unplaced=msg_unplaced)
                if entry is not None:
                    saved_names.append(entry["stored_name"])
                    filed = {"slot": entry["slot"], "stored_name": entry["stored_name"], "read_date": entry["read_date"],
                             **({"sector": entry["sector"]} if "sector" in entry else {})}
                    stored.append(filed)
                    msg_filed.append(filed)
                elif filename and filename not in msg_unplaced:
                    msg_unused.append(filename)
            unplaced.extend(msg_unplaced)
            if retry:
                continue
            state[msg_key] = saved_names
            if send_reply is not None:
                try:
                    _reply_to_sender(week, msg, subject, msg_filed, msg_unplaced, [n for n in msg_unused if n not in msg_unplaced],
                                     db_path=db_path if people_db is ... else people_db, send_reply=send_reply)
                except Exception as exc:  # noqa: BLE001 - a receipt that cannot be sent never stops the intake
                    log.warning("intake receipt failed for %s: %s", week.ending.isoformat(), type(exc).__name__)

        _save_ingested(week, inputs_root, state)
    except Exception as exc:  # noqa: BLE001 - inbox glitches must never block scheduled drafting
        log.warning("inbox ingestion failed for %s: %s", week.ending.isoformat(), type(exc).__name__)
    finally:
        if client is not None:
            try:
                client.logout()
            except Exception:  # noqa: BLE001
                pass

    return {"enabled": True, "checked_messages": checked, "stored": stored, "unplaced": unplaced}
