from __future__ import annotations

import csv
import io
import json
import logging
import re
import sqlite3
import threading
from typing import Any, Callable, Optional

from fastapi import Depends, Request
from fastapi.responses import Response

from api import auth, signin_limit
from cytonn_weekly import auto_store, db as database
from cytonn_weekly.report_types import WEEKLY, normalize_period
from cytonn_weekly.review import store as review_store
from cytonn_weekly.weekly import analyst, chart_uploads
from cytonn_weekly.weekly import inputs as weekly_inputs

import accounts
import edited
import review_chat

log = logging.getLogger("agentic")

_LOCK = threading.Lock()
COLUMNS = ("at", "who", "action", "section", "week", "detail", "before", "after")
MAX_TEXT = 4000
_MAX_BODY = 200_000   # a JSON request worth reading for its details; files are never read here
_REVIEW = {"keep": "Accepted a flagged item", "fix": "Marked an item as needing fixing", "change": "Rewrote text",
           "remove": "Removed text", "drop": "Removed a finding"}
_MMF = {"snip": "Uploaded the fund page", "read": "Read the fund page", "answer": "Answered a fund question", "fix": "Fixed a fund rate",
        "edit": "Edited the ranking", "add": "Added a fund", "generate": "Made the ranking"}

_LIMITED = {"/api/auth/login": "Sign-in blocked", "/api/auth/forgot-password": "Password reset blocked"}


def _db(path: Any) -> sqlite3.Connection:
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE IF NOT EXISTS activity (id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT, who TEXT, action TEXT, "
                "section TEXT, week TEXT, detail TEXT, before TEXT, after TEXT)")
    return con


def record(path: Any, who: str, action: str, section: str = "", week: str = "", detail: str = "", before: str = "", after: str = "") -> None:
    """One line of the audit log. A failure to write it is logged and never stops the work it describes."""
    try:
        with _LOCK, _db(path) as con:
            con.execute("INSERT INTO activity (at, who, action, section, week, detail, before, after) VALUES (datetime('now'), ?, ?, ?, ?, ?, ?, ?)",
                        (who, action, section, week, detail[:MAX_TEXT], before[:MAX_TEXT], after[:MAX_TEXT]))
    except sqlite3.Error as exc:
        log.warning("activity not recorded (%s): %s", action, type(exc).__name__)


def _just_said(path: Any, who: str, action: str) -> bool:
    """Whether this was logged in the last minute: a program that keeps trying must not fill the log."""
    try:
        with _LOCK, _db(path) as con:
            return con.execute("SELECT 1 FROM activity WHERE who = ? AND action = ? AND at > datetime('now', '-60 seconds') LIMIT 1",
                               (who, action)).fetchone() is not None
    except sqlite3.Error:
        return False


def entries(path: Any, section: str = "", week: str = "", who: str = "", limit: int = 500) -> list[dict[str, Any]]:
    wanted = [(column, value) for column, value in (("section", section), ("week", week), ("who", who)) if value]
    where = " WHERE " + " AND ".join(f"{column} = ?" for column, _ in wanted) if wanted else ""
    with _LOCK, _db(path) as con:
        rows = con.execute(f"SELECT {', '.join(COLUMNS)} FROM activity{where} ORDER BY id DESC LIMIT ?",
                           [*(value for _, value in wanted), limit]).fetchall()
    return [{**dict(zip(COLUMNS, row)), "at": f"{row[0].replace(' ', 'T')}Z"} for row in rows]


def _member(user_id: str) -> str:
    conn = database.open_db(accounts.users_db())
    try:
        row = conn.execute("SELECT name, email, role FROM users WHERE user_id = ?", (int(user_id),)).fetchone()
    finally:
        conn.close()
    return f"{row['name']} ({row['email']}, {row['role']})" if row else f"member {user_id}"


def _item(db: Any, week: str, section: str, index: Any) -> tuple[str, str]:
    """(label, text) of a review item as it stands before a change."""
    review = review_store.load_latest_review(section, report_type=WEEKLY, period=normalize_period(WEEKLY, week), db_path=db)
    if review is None or not isinstance(index, int) or not 0 <= index < len(review.review_items):
        return "", ""
    item = review.review_items[index]
    return item.ref, (item.context or {}).get("text", "")


def describe(method: str, path: str, query: Any, body: dict, db: Any) -> Optional[dict[str, str]]:
    """What a request is, in the words of the log: {action, section, week, detail, before, after}. None for requests not kept."""
    parts = path.removeprefix("/api/").split("/")
    head, rest = parts[0], parts[1:]

    def said(action: str, section: str = "", week: str = "", detail: str = "", before: str = "", after: str = "") -> dict[str, str]:
        return {"action": action, "section": section, "week": week, "detail": detail, "before": before, "after": after}

    if method == "GET":
        if head == "download" and len(rest) == 2:
            return said("Downloaded the Word file", "" if rest[1] == "all" else rest[1], rest[0])
        if head == "downloads" and rest:
            return said("Downloaded an earlier file", detail=rest[0])
        if head == "mmf" and rest[-1:] == ["pdf"]:
            return said("Downloaded the MMF ranking", "mmf", detail=rest[0])
        return None
    if head == "auth":
        if rest == ["login"]:
            return said("Signed in")
        if rest == ["set-password"]:
            return said("Set a password")
        if rest == ["users"]:
            return said("Added a team member", detail=f"{body.get('name', '')} ({body.get('email', '')}, {body.get('role', 'analyst')})")
        if rest[:1] == ["users"] and len(rest) >= 2 and rest[1].isdigit():
            action = {"resend-invite": "Sent an invite", "reset-password": "Sent a password reset"}.get(rest[-1], "Removed a team member")
            return said(action, detail=_member(rest[1]))
        return None
    if head == "assignments":
        return said("Assigned sections", detail=", ".join(f"{k}: {v or 'nobody'}" for k, v in (body.get("assignments") or {}).items()))
    if head == "upload" and len(rest) == 2:
        slot = weekly_inputs.BY_SLUG.get(rest[1])
        return said("Uploaded a file", slot.sections[0] if slot and slot.sections else "", rest[0],
                    f"{slot.title if slot else rest[1]}: {query.get('filename', '')}")
    if head == "snip" and len(rest) == 2:
        return said("Added a snip", "real_estate", rest[0], f"{rest[1]}: {query.get('filename', '')}")
    if head == "snip" and rest[-1:] == ["confirm"]:
        return said("Confirmed a snip", "real_estate", rest[0])
    if head == "charts" and len(rest) == 2:
        section = next((s["section"] for s in chart_uploads.slots() if s["key"] == rest[1]), "")
        return said("Uploaded a chart", section, rest[0], rest[1])
    if head == "form" and rest:
        keys = [*(body.get("fields") or {}), *(body.get("tables") or {}), *(body.get("confirm") or [])]
        known = [analyst.FIELDS.get(k) or analyst.TABLES.get(k) for k in keys]
        sections = {k.section for k in known if k}
        labels = ", ".join(f"{k.label}" for k in known if k) or ", ".join(map(str, keys))
        values = ", ".join(f"{k}: {v}" for k, v in (body.get("fields") or {}).items())
        return said("Entered figures" if body.get("fields") or body.get("tables") else "Confirmed figures",
                    sections.pop() if len(sections) == 1 else "", rest[0], labels, after=values)
    if head == "focus" and rest:
        return said("Set the Focus topic", "focus", rest[0], str(body.get("text", "")))
    if head == "sources" and len(rest) == 2:
        return said("Added a link", rest[1], rest[0], f"{body.get('subject', '')}: {body.get('url', '')}")
    if head == "draft" and len(rest) == 2:
        return said("Started a draft", rest[1], rest[0])
    if head == "final" and len(rest) == 2:
        return said("Uploaded an edited version", rest[1], rest[0], query.get("filename", ""))
    if head == "review" and rest[-1:] == ["decide"]:
        return said("Approved the section" if body.get("decision") == "approved" else "Rejected the section", rest[1], rest[0])
    if head == "review" and rest[-1:] == ["item"]:
        ref, text = _item(db, rest[0], rest[1], body.get("index"))
        action = body.get("action")
        return said(_REVIEW.get(action, "Reviewed an item"), rest[1], rest[0], ref, text if action in ("change", "remove", "drop") else "",
                    str(body.get("text") or ""))
    if head == "mmf" and len(rest) == 2:
        return said(_MMF.get(rest[1], "Changed the MMF ranking"), "mmf", detail=rest[0])
    if head == "notice" and rest[-1:] == ["check"]:
        return said(f"Checked the {rest[0]} notice", rest[0])
    return None   # reads and the chat's own saving


def register(app: Any, path: Callable[[], Any], db: Callable[[], Any]) -> None:
    """Every change and every download, logged once, from one place; and the admin's two reads of the log."""

    @app.middleware("http")
    async def audit(request: Request, call_next: Callable) -> Any:
        url, method, what, body = request.url.path, request.method, None, {}
        if url.startswith("/api/") and not url.startswith(("/api/history", "/api/activity")):
            try:
                if (method != "GET" and request.headers.get("content-type", "").startswith("application/json")
                        and int(request.headers.get("content-length") or 0) <= _MAX_BODY):
                    got = json.loads(await request.body() or b"{}")
                    body = got if isinstance(got, dict) else {}
                what = describe(method, url, request.query_params, body, db())
            except Exception as exc:  # noqa: BLE001 - the request is answered whatever the log makes of it
                log.warning("activity not described for %s: %s", re.sub(r"[^\w/\-]", "", url), type(exc).__name__)
        response = await call_next(request)
        if what or (response.status_code == 429 and url in _LIMITED):
            signing_in = url == "/api/auth/login"
            if response.status_code == 429 and url in _LIMITED:
                who = _who(request, body)
                if not _just_said(path(), who, _LIMITED[url]):
                    address = signin_limit.visitor_address(request)
                    record(path(), who, _LIMITED[url], detail=f"Too many attempts{f', from {address}' if address else ''}")
            elif response.status_code < 400 or (signing_in and response.status_code in (401, 403)):
                if response.status_code >= 400:
                    what["action"] = "Sign-in failed"
                record(path(), _who(request, body), **what)
        return response

    def admin() -> list[Any]:
        return [Depends(auth.require_admin)] if accounts.sign_in_on() else []

    @app.get("/api/activity", dependencies=admin())
    def activity(section: str = "", week: str = "", who: str = "") -> dict[str, Any]:
        with _LOCK, _db(path()) as con:
            people = [r[0] for r in con.execute("SELECT DISTINCT who FROM activity WHERE who != '' ORDER BY who")]
            weeks = [r[0] for r in con.execute("SELECT DISTINCT week FROM activity WHERE week != '' ORDER BY week DESC")]
        return {"entries": entries(path(), section, week, who), "people": people, "weeks": weeks}

    def sheet_of(columns: list[str], rows: list[dict[str, Any]], name: str) -> Response:
        out = io.StringIO()
        sheet = csv.writer(out)
        sheet.writerow(columns)
        for row in rows:
            # a cell that starts like a formula is kept as text when a spreadsheet opens the file
            sheet.writerow([f"'{row[c]}" if str(row[c]).startswith(("=", "+", "-", "@")) else row[c] for c in columns])
        return Response(out.getvalue().encode("utf-8-sig"), media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="{name}"'})

    @app.get("/api/corrections.csv", dependencies=admin())
    def corrections() -> Response:
        """What analysts corrected in each section each week."""
        return sheet_of(edited.CORRECTIONS, edited.corrections(path().parent), "cytonn-weekly-corrections.csv")

    @app.get("/api/activity.csv", dependencies=admin())
    def export(section: str = "", week: str = "", who: str = "") -> Response:
        return sheet_of(list(COLUMNS), entries(path(), section, week, who, limit=100_000), "cytonn-weekly-activity.csv")

    @app.get("/api/activity/trail/{week_ending}/{section}", dependencies=admin())
    def trail(week_ending: str, section: str) -> dict[str, Any]:
        """One week's section: what was done to it, oldest first, and what was flagged on its latest draft."""
        done = entries(path(), section, week_ending)[::-1]
        try:
            review = review_store.load_latest_review(section, report_type=WEEKLY, period=normalize_period(WEEKLY, week_ending), db_path=db())
        except ValueError:
            review = None
        seen = review_chat.view(review) if review else {"flagged": [], "decision": None}
        return {"entries": done, "decision": seen["decision"],
                "flagged": [{"ref": i["ref"], "why": "; ".join(i["why"]), "resolution": i["resolution"]} for i in seen["flagged"]]}


def _who(request: Request, body: dict) -> str:
    if not accounts.sign_in_on():
        return ""
    if request.url.path in _LIMITED:
        email = str(body.get("email", "")).strip().lower()
        known = {u["email"].lower(): u["name"] for u in auto_store.list_users_for_notification(accounts.users_db())}
        # someone without an account: what was typed is kept only when it reads as an email, because it may be a password
        return known.get(email) or (email if re.fullmatch(r"[^@\s]{1,64}@[^@\s]+\.[a-z]{2,}", email[:254]) else "Unknown email")
    try:
        return accounts.user_name(request)
    except Exception:  # noqa: BLE001 - setting a password is done before there is a session
        return ""
