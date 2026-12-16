from __future__ import annotations

import getpass
import json
import logging
import os
import sys
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "backend" / "src"), str(HERE.parent / "backend"), str(HERE)]

from fastapi import Depends, HTTPException, Request  # noqa: E402
from fastapi.responses import FileResponse, JSONResponse  # noqa: E402

from api import auth  # noqa: E402
from api.notify import app_base_url, send_plain_email  # noqa: E402
from api.scheduler import NAIROBI_TZ, assignment_friday  # noqa: E402
from cytonn_weekly import auto_store, db as database, sections  # noqa: E402

import mmf  # noqa: E402

log = logging.getLogger("agentic")
AUTO_HOUR = (0, 15)   # Saturday, when the old tool had Digital Payments ready


def users_db() -> Path:
    """The main tool's local database: its accounts, roles and section assignments."""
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


def assigned_mail(name: str, title: str, friday: str, link: str) -> tuple[str, str]:
    return (f"[Cytonn Weekly] {title} is yours for the week ending {friday}",
            f"Hi {name},\n\n{title} is assigned to you for the week ending {friday}.\n\nOpen the draft page:\n{link}\n\n-- Cytonn Weekly")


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
                "auto": os.environ.get("CYTONN_AUTO_WEEKLY", "").strip() == "1"}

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
            subject, body = assigned_mail(names[email], row["title"], friday, link_to(auth._base_url(request), row["slug"]))
            (sent if send_plain_email([email], subject, body) else failed).append(row["title"])
        return {"assignments": updated, "emailed": sent, "not_emailed": failed}


def weekly_round(friday: Any, draft_dp: Callable[[Any], Any], state: Path, send: Callable[..., bool] = send_plain_email) -> list[str]:
    """Once per week: tell each assignee where their draft page is, and draft Digital Payments, which needs no input, and send it.

    ``draft_dp(friday)`` returns (the Word file, whether it is a local-model draft); a local-model draft is never sent."""
    try:
        done = json.loads(state.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        done = []
    names = {u["email"].lower(): u["name"] for u in auto_store.list_users_for_notification(users_db())}
    sent = []
    for row in auto_store.list_assignments(users_db()):
        slug, email = row["slug"], (row["current_analyst"] or "").lower()
        if slug in done or email not in names:
            continue
        subject, body = assigned_mail(names[email], row["title"], friday.isoformat(), link_to(app_base_url(), slug))
        files = []
        if slug == "digital_payments":
            path, dev = draft_dp(friday)
            if dev:
                log.warning("Digital Payments was drafted by the local model, so it is not sent to anyone")
                continue
            files = [path]
        if send([email], subject, body, attachments=files):
            done.append(slug)
            sent.append(slug)
            state.parent.mkdir(parents=True, exist_ok=True)
            state.write_text(json.dumps(done), encoding="utf-8")
    return sent


def start_weekly(data: Path, draft_dp: Callable[[Any], Any], stop: threading.Event) -> None:
    """Off unless CYTONN_AUTO_WEEKLY=1: the old tool's scheduler, while it still runs, sends the same mail."""
    def loop() -> None:
        while not stop.wait(600):
            now = datetime.now(NAIROBI_TZ)
            if now.weekday() != 5 or (now.hour, now.minute) < AUTO_HOUR:
                continue
            friday = assignment_friday(now.date())
            try:
                weekly_round(friday, draft_dp, data / "auto" / f"{friday.isoformat()}.json")
            except Exception as exc:  # noqa: BLE001 - tried again at the next look
                log.warning("the weekly round failed: %s", type(exc).__name__)

    threading.Thread(target=loop, daemon=True).start()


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
