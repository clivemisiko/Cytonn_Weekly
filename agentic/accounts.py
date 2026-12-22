from __future__ import annotations

import getpass
import json
import logging
import os
import sys
import threading
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Callable, Optional

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "backend" / "src"), str(HERE.parent / "backend"), str(HERE)]

from fastapi import Depends, HTTPException, Request  # noqa: E402
from fastapi.responses import FileResponse, JSONResponse  # noqa: E402

from api import auth  # noqa: E402
from api.notify import app_base_url, render_email_html, send_plain_email  # noqa: E402
from api.scheduler import NAIROBI_TZ, NEEDS_NO_ANALYST_INPUT, assignment_friday, auto_enabled, schedule_settings  # noqa: E402
from cytonn_weekly import auto_store, db as database, sections  # noqa: E402

import mmf  # noqa: E402

log = logging.getLogger("agentic")


def users_db() -> Optional[Path]:   # None: the hosted database, when this app shares the main tool's accounts
    """The main tool's database: its accounts, roles and section assignments."""
    if os.environ.get("CYTONN_AGENTIC_SHARED_DB") == "1":
        return None
    mmf.MAIN_DATA.mkdir(parents=True, exist_ok=True)
    return mmf.MAIN_DATA / "app.db"


def sign_in_on() -> bool:
    return bool(os.environ.get(auth.JWT_SECRET_ENV, "").strip()) and os.environ.get(auth.REQUIRE_AUTH_ENV, "").strip() != "0"


def link_to(base: str, slug: str) -> str:
    return f"{base}/?section={slug}"


def user_name(request: Request) -> str:
    """The signed-in person's name; empty without sign-in."""
    if not sign_in_on():
        return ""
    email = str(auth.require_auth(request).get("email", "")).lower()
    return next((u["name"] for u in auto_store.list_users_for_notification(users_db()) if u["email"].lower() == email), email)


def user_email(request: Request) -> str:
    return str(auth.require_auth(request).get("email", "")).lower() if sign_in_on() else ""


def assignees(request: Request) -> dict[str, dict[str, Any]]:
    """Who each section is with this week, by first name, and whether that is the person asking. Empty without sign-in."""
    if not sign_in_on():
        return {}
    email = str(auth.require_auth(request).get("email", "")).lower()
    names = {u["email"].lower(): u["name"] for u in auto_store.list_users_for_notification(users_db())}
    out = {}
    for row in auto_store.list_assignments(users_db()):
        holder = (row["current_analyst"] or "").lower()
        if holder in names:
            out[row["slug"]] = {"who": (names[holder].split() or [holder])[0], "mine": holder == email}
    return out


def drafts_itself(slug: str) -> bool:
    """True when the draft appears with nothing from the analyst: automatic work is on and the section needs no input.
    The others need the analyst's inputs, so they are never drafted automatically and their email asks the analyst to open them."""
    return auto_enabled() and sign_in_on() and slug in NEEDS_NO_ANALYST_INPUT


def automatic_note(slug: str, friday: date, request: Request) -> dict[str, Any] | None:
    """When a section drafts itself and who is emailed, by first name ("you" for the person asking); None once the week's window is over."""
    if not drafts_itself(slug):
        return None
    saturday, times = friday + timedelta(days=1), schedule_settings()
    if datetime.now(NAIROBI_TZ) > datetime.combine(saturday, time.fromisoformat(times["end_sat"]), NAIROBI_TZ):
        return None
    me = str(auth.require_auth(request).get("email", "")).lower()
    people = auto_store.section_recipients(slug, users_db())
    return {"when": f"Saturday {saturday.day} {saturday:%b} from {times['dp_ready_sat']}",
            "to": ["you" if u["email"].lower() == me else (u["name"].split() or [u["email"]])[0] for u in people]}


def assigned_mail(name: str, title: str, friday: str, link: str, automatic: bool = False) -> tuple[str, str]:
    ask = ("The draft is generated automatically, and you will be emailed the Word file to review. "
           "You can also open the section in the assistant now:" if automatic
           else "Please open the section in the assistant to draft it when ready:")
    return (f"[Cytonn Weekly] Section Assigned: {title} (Week ending {friday})",
            f"Dear {name},\n\nYou have been assigned {title} for the week ending {friday}.\n\n{ask}\n{link}\n\n-- Cytonn Weekly")


def assigned_mail_html(name: str, title: str, friday: str, link: str, automatic: bool = False) -> str:
    tail = (
        "The draft is generated automatically, and you will be emailed the Word file to review. "
        "You can also open the section in the assistant now."
        if automatic
        else "Please open the section in the assistant to draft it when ready."
    )
    return render_email_html(
        eyebrow="SECTION ASSIGNED",
        heading=f"{title} is assigned to you",
        period=f"Week ending {friday}",
        tone="teal",
        paragraphs=(f"Dear {name},", f"You have been assigned {title} for the week ending {friday}.", tail),
        buttons=((f"Open {title}", link),),
    )


def register(app: Any, index: Path) -> None:
    if not sign_in_on():
        app.get("/api/session")(lambda: {"sign_in": False, "user": None})
        return
    sections.init_db(users_db())
    os.environ[auth.REQUIRE_AUTH_ENV] = "1"
    gate = auth.make_gate(users_db())

    @app.middleware("http")
    async def signed_in(request: Request, call_next: Callable) -> Any:
        path = request.url.path
        if path.startswith("/api/") and not path.startswith("/api/auth/") and path != "/api/session":
            try:
                if path.startswith("/api/assignments") or path == "/api/hello" or (request.method == "GET" and path.startswith("/api/downloads")):
                    auth.require_auth(request)   # reviewers may use these (downloads are read only); the routes check the role themselves
                else:
                    gate(request)
            except HTTPException as exc:
                return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)
        return await call_next(request)

    app.include_router(auth.make_router(users_db()))

    @app.get("/api/session")
    def session(request: Request) -> dict[str, Any]:
        try:
            held = auth.require_auth(request)
        except HTTPException:
            held = None
        conn = database.open_db(users_db())
        try:
            row = held and conn.execute("SELECT name, email, role, user_id FROM users WHERE user_id = ?", (held["sub"],)).fetchone()
            empty = not conn.execute("SELECT COUNT(*) AS n FROM users WHERE password_hash IS NOT NULL").fetchone()["n"]
        finally:
            conn.close()
        return {"sign_in": True, "no_accounts": empty,
                "user": row and {"name": row["name"], "email": row["email"], "role": row["role"], "user_id": row["user_id"]},
                "auto": os.environ.get("CYTONN_AUTO_DRAFT_ENABLED", "").strip() == "1"}

    app.get("/set-password")(lambda: FileResponse(index))

    @app.get("/api/assignments")
    def get_assignments(user: dict = Depends(auth.require_reviewer)) -> dict[str, Any]:
        return {"week_ending": assignment_friday().isoformat(), "assignments": auto_store.list_assignments(users_db()),
                "analysts": [u for u in auto_store.list_users_for_notification(users_db()) if u["role"] == "analyst"]}

    @app.put("/api/assignments")
    async def put_assignments(request: Request, user: dict = Depends(auth.require_reviewer)) -> dict[str, Any]:
        wanted = (await request.json()).get("assignments") or {}
        before = {a["slug"]: (a["current_analyst"] or "").lower() for a in auto_store.list_assignments(users_db())}
        try:
            updated = auto_store.set_assignments(wanted, users_db())
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        names = {u["email"].lower(): u["name"] for u in auto_store.list_users_for_notification(users_db())}
        sent, failed, friday = [], [], assignment_friday().isoformat()
        for row in updated:
            email = (row["current_analyst"] or "").lower()
            if not email or email == before.get(row["slug"]) or email not in names:
                continue
            link = link_to(auth._base_url(request), row["slug"])
            auto = drafts_itself(row["slug"])
            subject, body = assigned_mail(names[email], row["title"], friday, link, auto)
            html = assigned_mail_html(names[email], row["title"], friday, link, auto)
            (sent if send_plain_email([email], subject, body, html=html) else failed).append(row["title"])
        return {"assignments": updated, "emailed": sent, "not_emailed": failed}


def make_admin(email: str, name: str) -> None:
    """The first account, typed by the person at the machine; everyone else is invited from the Admin page."""
    password = getpass.getpass("New password (min 8 chars): ")
    if len(password) < 8 or password != getpass.getpass("Repeat password: "):
        sys.exit("Nothing saved: the passwords must match and be at least 8 characters.")
    sections.init_db(users_db())
    conn = database.open_db(users_db())
    try:
        with conn.transaction():
            if conn.execute("SELECT 1 FROM users WHERE email = ?", (email,)).fetchone():
                conn.execute("UPDATE users SET password_hash = ?, role = 'admin', invite_token = NULL WHERE email = ?", (auth._hash_password(password), email))
            else:
                conn.insert("INSERT INTO users (email, name, role, password_hash, created_at) VALUES (?, ?, 'admin', ?, ?)",
                            (email, name, auth._hash_password(password), datetime.now(NAIROBI_TZ).isoformat(timespec="seconds")), "user_id")
    finally:
        conn.close()
    print(f"{email} can now sign in as an admin.")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit('usage: python accounts.py you@example.com "Your Name"')
    make_admin(sys.argv[1].strip().lower(), sys.argv[2].strip())
