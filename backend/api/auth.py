"""Authentication: JWT login, invite-only signup, password reset, admin user management.

The app is invite-only: an admin seeds users (name + email), the system sends a
"set your password" email, and the user follows the link to pick a password.  Passwords
are hashed with bcrypt.  A sign-in is a login session kept on the server (table login_sessions): the JWT carries
its id ("sid"), so signing out, a password change or a removed account ends the session at once, not when the token
runs out.  Repeated failed sign-ins and reset requests are slowed down (signin_limit.py).  "Keep me signed in" gives a session of SESSION_REMEMBER_SECONDS with a cookie that outlives the browser;
without it the session lasts SESSION_SHORT_SECONDS and the cookie goes when the browser closes.

Routes:
    POST /api/auth/login            email + password -> JWT
    POST /api/auth/set-password     token + new password (from the invite or reset link)
    POST /api/auth/forgot-password  email -> sends a reset link
    POST /api/auth/logout           end this session
    POST /api/auth/logout-all       end every session of the signed-in user (every browser and computer)
    GET  /api/auth/sessions         the signed-in user's open sessions
    GET  /api/auth/me               the logged-in user (from the JWT)
    GET  /api/auth/users            (admin) list all users
    POST /api/auth/users            (admin) add a user and send the invite
    DELETE /api/auth/users/{id}     (admin) remove a user
    POST /api/auth/users/{id}/resend-invite   (admin) resend the invite email
    POST /api/auth/users/{id}/reset-password  (admin) trigger a password reset for a user
"""

from __future__ import annotations

import hashlib
import logging
import os
import secrets
import threading
from datetime import datetime, timedelta, timezone
from typing import Optional

import bcrypt
import jwt
import time
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from pydantic import BaseModel, EmailStr

from api import signin_limit
from api.notify import APP_BASE_URL_ENV, render_email_html, send_plain_email
from cytonn_weekly import db as database

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Environment
# ---------------------------------------------------------------------------
JWT_SECRET_ENV = "CYTONN_JWT_SECRET"
JWT_ALGORITHM = "HS256"
SESSION_REMEMBER_SECONDS = 14 * 24 * 3600   # "Keep me signed in": two weeks from signing in
SESSION_SHORT_SECONDS = 12 * 3600            # otherwise a working day, and the cookie ends with the browser
JWT_EXPIRY_SECONDS = SESSION_REMEMBER_SECONDS   # the longest a token can live; its session may end sooner
SESSION_CHECK_SECONDS = 30                   # how long "this session is still open" is remembered per session
MAX_USERS = 12
# The browser cannot put a header on an image, a download link or the run's event stream, so the login also sets
# this HttpOnly cookie and the API accepts either the Bearer header or the cookie.  SameSite=Lax keeps other sites'
# forms and scripts from riding on it.
COOKIE_NAME = "cytonn_session"
# Left in a browser that has signed in, so someone guessing that person's password elsewhere never makes them wait here.
KNOWN_COOKIE = "cytonn_known"
KNOWN_SECONDS = 180 * 24 * 3600
REQUIRE_AUTH_ENV = "CYTONN_REQUIRE_AUTH"   # "1" on the server: every /api route except OPEN_PATHS needs a login
OPEN_PATHS = {"/api/health"}               # the container health check has no login
ACTIVE_CACHE_SECONDS = 60                  # how long "this user still exists" is remembered per user

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _jwt_secret() -> str:
    secret = os.environ.get(JWT_SECRET_ENV, "").strip()
    if not secret:
        raise RuntimeError(f"{JWT_SECRET_ENV} is not set")
    return secret


def _hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def _check_password(password: str, hashed: str) -> bool:
    return bcrypt.checkpw(password.encode(), hashed.encode())


REFUSED = "Invalid email or password. If you have not set a password yet, use the link in your invite email."
_NO_ACCOUNT_HASH = _hash_password(secrets.token_urlsafe(16))   # checked when there is no account, so the answer takes as long


def _make_token(user_id: int, email: str, role: str, sid: str = "", seconds: int = JWT_EXPIRY_SECONDS) -> str:
    payload = {
        "sub": user_id,
        "email": email,
        "role": role,
        "iat": int(time.time()),
        "exp": int(time.time()) + seconds,
    }
    if sid:
        payload["sid"] = sid
    return jwt.encode(payload, _jwt_secret(), algorithm=JWT_ALGORITHM)


# ---------------------------------------------------------------------------
# Login sessions (server side)
# ---------------------------------------------------------------------------
_UNSET = object()
_sessions_db = _UNSET                       # set by make_router: where login_sessions lives; unset, tokens are not checked
_open_sessions: dict[str, tuple[int, float]] = {}   # sid hash -> (user_id, when it was last confirmed open)


def _sid_key(sid: str) -> str:
    """Only a hash of the session id is stored, so a copy of the database cannot be used to sign in."""
    return hashlib.sha256(sid.encode()).hexdigest()


def _device(request: Request) -> str:
    """A short, readable name for the browser, for the "where you are signed in" list."""
    agent = request.headers.get("user-agent", "")
    browser = next((n for k, n in (("Edg/", "Edge"), ("OPR/", "Opera"), ("Chrome/", "Chrome"), ("Firefox/", "Firefox"),
                                    ("Safari/", "Safari")) if k in agent), "")
    system = next((n for k, n in (("Windows", "Windows"), ("Android", "Android"), ("iPhone", "iPhone"), ("iPad", "iPad"),
                                   ("Mac OS", "Mac"), ("Linux", "Linux")) if k in agent), "")
    return " on ".join(p for p in (browser, system) if p) or (agent[:60] if agent else "Unknown browser")


def _start_session(conn, user_id: int, remember: bool, request: Request) -> tuple[str, int]:
    """Open a session for the user; the id to put in the token and how many seconds it lasts.  Clears long-ended rows."""
    seconds = SESSION_REMEMBER_SECONDS if remember else SESSION_SHORT_SECONDS
    sid, now = secrets.token_urlsafe(32), datetime.now(timezone.utc)
    stamp = now.isoformat(timespec="seconds")
    with conn.transaction():
        conn.execute("DELETE FROM login_sessions WHERE expires_at < ? OR ended_at < ?",
                     ((now - timedelta(days=30)).isoformat(timespec="seconds"),) * 2)
        conn.execute("INSERT INTO login_sessions (session_id, user_id, created_at, last_seen_at, expires_at, remember, device) "
                     "VALUES (?, ?, ?, ?, ?, ?, ?)",
                     (_sid_key(sid), user_id, stamp, stamp, (now + timedelta(seconds=seconds)).isoformat(timespec="seconds"),
                      1 if remember else 0, _device(request)))
    return sid, seconds


def _end_sessions(conn, user_id: Optional[int] = None, sid: str = "") -> None:
    """End one session (by its id) or every open session of a user."""
    stamp = _now()
    with conn.transaction():
        if sid:
            conn.execute("UPDATE login_sessions SET ended_at = ? WHERE session_id = ? AND ended_at IS NULL", (stamp, _sid_key(sid)))
        else:
            conn.execute("UPDATE login_sessions SET ended_at = ? WHERE user_id = ? AND ended_at IS NULL", (stamp, user_id))
    for key, (uid, _) in list(_open_sessions.items()):
        if (sid and key == _sid_key(sid)) or (not sid and uid == user_id):
            _open_sessions.pop(key, None)


def _check_session(payload: dict) -> None:
    """Refuse a token whose session has ended, run out, or never existed (a token from before sessions)."""
    if _sessions_db is _UNSET:
        return
    sid = str(payload.get("sid") or "")
    if not sid:
        raise HTTPException(401, "Please sign in again")
    key = _sid_key(sid)
    held = _open_sessions.get(key)
    if held and held[0] == payload.get("sub") and time.monotonic() - held[1] < SESSION_CHECK_SECONDS:
        return
    conn = database.open_db(_sessions_db)
    try:
        row = conn.execute("SELECT user_id, expires_at, ended_at FROM login_sessions WHERE session_id = ?", (key,)).fetchone()
        if not row or row["ended_at"] or row["user_id"] != payload.get("sub") or row["expires_at"] <= _now():
            _open_sessions.pop(key, None)
            raise HTTPException(401, "Your sign-in has ended. Please sign in again")
        with conn.transaction():
            conn.execute("UPDATE login_sessions SET last_seen_at = ? WHERE session_id = ?", (_now(), key))
    finally:
        conn.close()
    _open_sessions[key] = (row["user_id"], time.monotonic())


def _invite_token() -> str:
    return secrets.token_urlsafe(32)


def _send_email(to: str, subject: str, body: str, html: Optional[str] = None) -> None:
    """Send an email by the same settings as every other email (Gmail, an SMTP host, or a local catcher). Runs in a background thread so the API answers at once."""
    threading.Thread(target=send_plain_email, args=([to], subject, body), kwargs={"html": html}, daemon=True).start()


def _send_invite(email: str, name: str, token: str, base_url: str) -> None:
    link = f"{base_url}/set-password?token={token}"
    subject = "Cytonn Weekly - Set your password"
    body = (
        f"Hi {name},\n\n"
        f"You have been invited to Cytonn Weekly, the AI-assisted report generator.\n\n"
        f"Set your password here:\n{link}\n\n"
        f"This link is single-use. If it has expired, ask your admin to resend it.\n\n"
        f"-- Cytonn Weekly"
    )
    html = render_email_html(
        eyebrow="INVITATION",
        heading="Set your password",
        paragraphs=(f"Hi {name},", "You have been invited to Cytonn Weekly, the AI-assisted report generator.",
                    "This link is single-use. If it has expired, ask your admin to resend it."),
        buttons=(("Set your password", link),),
    )
    _send_email(email, subject, body, html)


def _send_reset(email: str, name: str, token: str, base_url: str) -> None:
    link = f"{base_url}/set-password?token={token}"
    subject = "Cytonn Weekly - Reset your password"
    body = (
        f"Hi {name},\n\n"
        f"A password reset was requested for your Cytonn Weekly account.\n\n"
        f"Set a new password here:\n{link}\n\n"
        f"If you did not request this, ignore this email.\n\n"
        f"-- Cytonn Weekly"
    )
    html = render_email_html(
        eyebrow="PASSWORD RESET",
        heading="Reset your password",
        paragraphs=(f"Hi {name},", "A password reset was requested for your Cytonn Weekly account.",
                    "If you did not request this, ignore this email."),
        buttons=(("Set a new password", link),),
    )
    _send_email(email, subject, body, html)


# ---------------------------------------------------------------------------
# Auth dependency
# ---------------------------------------------------------------------------

def _get_current_user(request: Request) -> dict:
    """Extract and validate the JWT from the Authorization header.  Returns the payload dict."""
    auth = request.headers.get("Authorization", "")
    token = auth[7:] if auth.startswith("Bearer ") else request.cookies.get(COOKIE_NAME, "")
    if not token:
        raise HTTPException(401, "Not authenticated")
    try:
        payload = jwt.decode(token, _jwt_secret(), algorithms=[JWT_ALGORITHM])
    except jwt.ExpiredSignatureError:
        raise HTTPException(401, "Token expired")
    except jwt.InvalidTokenError:
        raise HTTPException(401, "Invalid token")
    _check_session(payload)
    return payload


def _set_cookie(response: Response, token: str, request: Request, max_age: Optional[int] = None) -> None:
    """max_age None: a cookie that lasts until the browser closes ("Keep me signed in" left unticked)."""
    response.set_cookie(COOKIE_NAME, token, max_age=max_age, httponly=True, samesite="lax", path="/",
                        secure=request.headers.get("origin", "").startswith("https://"))


def _known_browser(request: Request, email: str) -> str:
    """The id of this browser if this person has signed in on it before, else "".  Signed with a key of its own, so the
    cookie can never be used as a login."""
    try:
        held = jwt.decode(request.cookies.get(KNOWN_COOKIE, ""), _jwt_secret() + ":known", algorithms=[JWT_ALGORITHM])
    except jwt.InvalidTokenError:
        return ""
    return str(held.get("id") or "") if held.get("email") == email else ""


def _remember_browser(response: Response, request: Request, email: str) -> None:
    if _known_browser(request, email):
        return
    token = jwt.encode({"id": secrets.token_hex(16), "email": email, "exp": int(time.time()) + KNOWN_SECONDS},
                       _jwt_secret() + ":known", algorithm=JWT_ALGORITHM)
    response.set_cookie(KNOWN_COOKIE, token, max_age=KNOWN_SECONDS, httponly=True, samesite="lax", path="/api/auth",
                        secure=request.headers.get("origin", "").startswith("https://"))


def _signin_keys(request: Request, email: str) -> dict[str, int]:
    """What a sign-in attempt counts against, the person's own key first."""
    if browser := _known_browser(request, email):
        return {f"browser {browser}": signin_limit.FREE_HERE}
    everyone = {f"account {email}": signin_limit.FREE_ACCOUNT}
    if address := signin_limit.visitor_address(request):
        return {f"account {email} from {address}": signin_limit.FREE_HERE, **everyone, f"address {address}": signin_limit.FREE_ADDRESS}
    return everyone


def _reset_keys(request: Request, email: str) -> dict[str, int]:
    if browser := _known_browser(request, email):
        return {f"reset browser {browser}": signin_limit.FREE_RESETS}
    address = signin_limit.visitor_address(request)
    return {f"reset {email}": signin_limit.FREE_RESETS, **({f"reset address {address}": signin_limit.FREE_RESETS_ADDRESS} if address else {})}


_active: dict[int, float] = {}   # user_id -> when "still exists" was last confirmed


def make_gate(db_path):
    """A dependency for every non-auth router: with CYTONN_REQUIRE_AUTH=1 the caller must hold a valid login for a user
    that still exists.  Unset (tests, local dev) it lets everything through."""
    def gate(request: Request) -> None:
        if os.environ.get(REQUIRE_AUTH_ENV, "").strip() != "1" or request.url.path in OPEN_PATHS:
            if request.url.path not in OPEN_PATHS and auth_token(request):
                try:
                    held = _get_current_user(request)
                except HTTPException:
                    return   # no valid login: with login required that is refused below, without it the route is open as before
                if held.get("role") == "reviewer":
                    raise HTTPException(403, "Reviewers may only use the Assignments page")
            return
        user = _get_current_user(request)
        if user.get("role") == "reviewer":
            raise HTTPException(403, "Reviewers may only use the Assignments page")
        uid = user.get("sub")
        if time.monotonic() - _active.get(uid, -1e9) < ACTIVE_CACHE_SECONDS:
            return
        conn = database.open_db(db_path)
        try:
            row = conn.execute("SELECT user_id FROM users WHERE user_id = ?", (uid,)).fetchone()
        finally:
            conn.close()
        if not row:
            _active.pop(uid, None)
            raise HTTPException(401, "User no longer has access")
        _active[uid] = time.monotonic()
    return gate


def auth_token(request: Request) -> str:
    header = request.headers.get("Authorization", "")
    return header[7:] if header.startswith("Bearer ") else request.cookies.get(COOKIE_NAME, "")


def require_auth(request: Request) -> dict:
    """FastAPI dependency: the logged-in user's JWT payload."""
    return _get_current_user(request)


def require_admin(request: Request) -> dict:
    """FastAPI dependency: the logged-in user must be an admin."""
    user = _get_current_user(request)
    if user.get("role") != "admin":
        raise HTTPException(403, "Admin access required")
    return user


def require_reviewer(request: Request) -> dict:
    """FastAPI dependency: the logged-in user must be a reviewer or an admin."""
    user = _get_current_user(request)
    if user.get("role") not in ("admin", "reviewer"):
        raise HTTPException(403, "Reviewer access required")
    return user


# ---------------------------------------------------------------------------
# Request schemas
# ---------------------------------------------------------------------------

class LoginRequest(BaseModel):
    email: str
    password: str
    remember: bool = True   # "Keep me signed in"


class SetPasswordRequest(BaseModel):
    token: str
    password: str


class ForgotPasswordRequest(BaseModel):
    email: str


class AddUserRequest(BaseModel):
    email: str
    name: str
    role: str = "analyst"


# ---------------------------------------------------------------------------
# Router
# ---------------------------------------------------------------------------

def _base_url(request: Request) -> str:
    """The origin the frontend is served from (for email links).

    The configured address when there is one: the headers below are the caller's own words, and a password link must not
    be sent to an address a stranger typed.  Without one it uses the Origin header when present (the browser sends it on every POST), then
    Referer, then falls back to the request's own URL.
    """
    configured = os.environ.get(APP_BASE_URL_ENV, "").strip().rstrip("/")
    if configured:
        return configured
    origin = request.headers.get("origin")
    if origin:
        return origin.rstrip("/")
    referer = request.headers.get("referer")
    if referer:
        from urllib.parse import urlsplit
        parts = urlsplit(referer)
        return f"{parts.scheme}://{parts.netloc}"
    return str(request.base_url).rstrip("/")


def make_router(db_path) -> APIRouter:
    global _sessions_db
    _sessions_db = db_path
    _open_sessions.clear()
    router = APIRouter()

    # -- Login ---------------------------------------------------------------
    @router.post("/api/auth/login")
    def login(body: LoginRequest, request: Request, response: Response):
        email = body.email.strip().lower()
        keys = _signin_keys(request, email)
        attempt = signin_limit.claim(db_path, keys, "sign-in attempts")
        conn = database.open_db(db_path)
        try:
            row = conn.execute("SELECT user_id, email, name, role, password_hash FROM users WHERE email = ?",
                               (email,)).fetchone()
        finally:
            conn.close()
        # the same work and the same words whether or not the account exists or has a password yet
        held = row["password_hash"] if row and row["password_hash"] else ""
        if not _check_password(body.password, held or _NO_ACCOUNT_HASH) or not held:
            raise HTTPException(401, REFUSED)
        conn = database.open_db(db_path)
        try:
            signin_limit.succeeded(conn, attempt, next(iter(keys)))
            sid, seconds = _start_session(conn, row["user_id"], body.remember, request)
        finally:
            conn.close()
        token = _make_token(row["user_id"], row["email"], row["role"], sid, seconds)
        _set_cookie(response, token, request, seconds if body.remember else None)
        _remember_browser(response, request, email)
        return {"token": token, "expires_in": seconds,
                "user": {"user_id": row["user_id"], "email": row["email"], "name": row["name"], "role": row["role"]}}

    def _held_session(request: Request) -> dict:
        """The token's claims, read without the session check, so an ended session can still be signed out of."""
        try:
            return jwt.decode(auth_token(request), _jwt_secret(), algorithms=[JWT_ALGORITHM])
        except jwt.InvalidTokenError:
            return {}

    @router.post("/api/auth/logout")
    def logout(request: Request, response: Response):
        sid = str(_held_session(request).get("sid") or "")
        if sid:
            conn = database.open_db(db_path)
            try:
                _end_sessions(conn, sid=sid)
            finally:
                conn.close()
        response.delete_cookie(COOKIE_NAME, path="/")
        return {"ok": True}

    @router.post("/api/auth/logout-all")
    def logout_all(response: Response, user: dict = Depends(require_auth)):
        conn = database.open_db(db_path)
        try:
            _end_sessions(conn, user_id=user["sub"])
        finally:
            conn.close()
        response.delete_cookie(COOKIE_NAME, path="/")
        return {"ok": True}

    @router.get("/api/auth/sessions")
    def my_sessions(user: dict = Depends(require_auth)):
        conn = database.open_db(db_path)
        try:
            rows = conn.execute("SELECT session_id, created_at, last_seen_at, expires_at, remember, device FROM login_sessions "
                                "WHERE user_id = ? AND ended_at IS NULL AND expires_at > ? ORDER BY last_seen_at DESC",
                                (user["sub"], _now())).fetchall()
        finally:
            conn.close()
        mine = _sid_key(str(user.get("sid") or ""))
        return {"sessions": [{"device": r["device"], "signed_in_at": r["created_at"], "last_seen_at": r["last_seen_at"],
                              "expires_at": r["expires_at"], "remember": bool(r["remember"]), "this_one": r["session_id"] == mine}
                             for r in rows]}

    # -- Set password (from invite or reset link) ----------------------------
    @router.post("/api/auth/set-password")
    def set_password(body: SetPasswordRequest, request: Request, response: Response):
        if len(body.password) < 8:
            raise HTTPException(422, "Password must be at least 8 characters")
        conn = database.open_db(db_path)
        try:
            row = conn.execute("SELECT user_id, email, name, role, invite_token FROM users WHERE invite_token = ?",
                               (body.token,)).fetchone()
            if not row:
                raise HTTPException(400, "Invalid or expired link. Ask your admin to resend the invite.")
            hashed = _hash_password(body.password)
            now = _now()
            with conn.transaction():
                conn.execute("UPDATE users SET password_hash = ?, invite_token = NULL, password_set_at = ? WHERE user_id = ?",
                             (hashed, now, row["user_id"]))
            _end_sessions(conn, user_id=row["user_id"])   # a new password signs the old one out everywhere
            sid, seconds = _start_session(conn, row["user_id"], True, request)
        finally:
            conn.close()
        token = _make_token(row["user_id"], row["email"], row["role"], sid, seconds)
        _set_cookie(response, token, request, seconds)
        _remember_browser(response, request, row["email"])
        return {"token": token, "expires_in": seconds,
                "user": {"user_id": row["user_id"], "email": row["email"], "name": row["name"], "role": row["role"]}}

    # -- Forgot password -----------------------------------------------------
    def send_link(email: str, base_url: str) -> None:
        conn = database.open_db(db_path)
        try:
            row = conn.execute("SELECT user_id, email, name FROM users WHERE email = ?", (email,)).fetchone()
            if row:
                token = _invite_token()
                with conn.transaction():
                    conn.execute("UPDATE users SET invite_token = ?, invite_sent_at = ? WHERE user_id = ?",
                                 (token, _now(), row["user_id"]))
                _send_reset(row["email"], row["name"], token, base_url)
        finally:
            conn.close()

    @router.post("/api/auth/forgot-password")
    def forgot_password(body: ForgotPasswordRequest, request: Request, later: BackgroundTasks):
        email = body.email.strip().lower()
        signin_limit.claim(db_path, _reset_keys(request, email), "reset requests")
        # Always say OK, and look the account up after answering, so neither the words nor the time taken say if it exists
        later.add_task(send_link, email, _base_url(request))
        return {"ok": True}

    # -- Current user --------------------------------------------------------
    @router.get("/api/auth/me")
    def me(request: Request, response: Response, user: dict = Depends(require_auth)):
        if not request.cookies.get(COOKIE_NAME):   # a login from before the cookie existed, or a cleared cookie
            _set_cookie(response, auth_token(request), request)
        _remember_browser(response, request, str(user.get("email") or ""))   # a sign-in from before this cookie existed
        conn = database.open_db(db_path)
        try:
            row = conn.execute("SELECT user_id, email, name, role FROM users WHERE user_id = ?",
                               (user["sub"],)).fetchone()
        finally:
            conn.close()
        if not row:
            raise HTTPException(401, "User not found")
        return {"user_id": row["user_id"], "email": row["email"], "name": row["name"], "role": row["role"]}

    # -- Admin: list users ---------------------------------------------------
    @router.get("/api/auth/users")
    def list_users(admin: dict = Depends(require_admin)):
        conn = database.open_db(db_path)
        try:
            rows = conn.execute(
                "SELECT user_id, email, name, role, invite_sent_at, password_set_at, created_at FROM users ORDER BY user_id"
            ).fetchall()
        finally:
            conn.close()
        return {"users": [{"user_id": r["user_id"], "email": r["email"], "name": r["name"], "role": r["role"],
                 "invite_sent_at": r["invite_sent_at"], "password_set_at": r["password_set_at"],
                 "created_at": r["created_at"]} for r in rows]}

    # -- Admin: add user -----------------------------------------------------
    @router.post("/api/auth/users", status_code=201)
    def add_user(body: AddUserRequest, request: Request, admin: dict = Depends(require_admin)):
        if body.role not in ("admin", "analyst", "reviewer"):
            raise HTTPException(422, "Role must be admin, analyst or reviewer")
        conn = database.open_db(db_path)
        try:
            count = conn.execute("SELECT COUNT(*) AS n FROM users").fetchone()["n"]
            if count >= MAX_USERS:
                raise HTTPException(409, f"Maximum of {MAX_USERS} users reached")
            existing = conn.execute("SELECT user_id FROM users WHERE email = ?",
                                    (body.email.strip().lower(),)).fetchone()
            if existing:
                raise HTTPException(409, "A user with this email already exists")
            token = _invite_token()
            now = _now()
            with conn.transaction():
                user_id = conn.insert(
                    "INSERT INTO users (email, name, role, invite_token, invite_sent_at, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (body.email.strip().lower(), body.name.strip(), body.role, token, now, now),
                    "user_id",
                )
        finally:
            conn.close()
        _send_invite(body.email.strip().lower(), body.name.strip(), token, _base_url(request))
        return {"user_id": user_id, "email": body.email.strip().lower(), "name": body.name.strip(), "role": body.role,
                "invite_sent_at": now, "password_set_at": None, "created_at": now}

    # -- Admin: delete user --------------------------------------------------
    @router.delete("/api/auth/users/{user_id}")
    def delete_user(user_id: int, admin: dict = Depends(require_admin)):
        if admin["sub"] == user_id:
            raise HTTPException(409, "You cannot remove yourself")
        conn = database.open_db(db_path)
        try:
            row = conn.execute("SELECT user_id FROM users WHERE user_id = ?", (user_id,)).fetchone()
            if not row:
                raise HTTPException(404, "User not found")
            _end_sessions(conn, user_id=user_id)
            with conn.transaction():
                conn.execute("DELETE FROM login_sessions WHERE user_id = ?", (user_id,))
                conn.execute("DELETE FROM users WHERE user_id = ?", (user_id,))
            _active.pop(user_id, None)
        finally:
            conn.close()
        return {"ok": True}

    # -- Admin: resend invite ------------------------------------------------
    @router.post("/api/auth/users/{user_id}/resend-invite")
    def resend_invite(user_id: int, request: Request, admin: dict = Depends(require_admin)):
        conn = database.open_db(db_path)
        try:
            row = conn.execute("SELECT user_id, email, name FROM users WHERE user_id = ?", (user_id,)).fetchone()
            if not row:
                raise HTTPException(404, "User not found")
            token = _invite_token()
            with conn.transaction():
                conn.execute("UPDATE users SET invite_token = ?, invite_sent_at = ? WHERE user_id = ?",
                             (token, _now(), row["user_id"]))
        finally:
            conn.close()
        _send_invite(row["email"], row["name"], token, _base_url(request))
        return {"ok": True}

    # -- Admin: reset password for a user ------------------------------------
    @router.post("/api/auth/users/{user_id}/reset-password")
    def admin_reset_password(user_id: int, request: Request, admin: dict = Depends(require_admin)):
        conn = database.open_db(db_path)
        try:
            row = conn.execute("SELECT user_id, email, name FROM users WHERE user_id = ?", (user_id,)).fetchone()
            if not row:
                raise HTTPException(404, "User not found")
            token = _invite_token()
            with conn.transaction():
                conn.execute("UPDATE users SET invite_token = ?, invite_sent_at = ?, password_hash = NULL, password_set_at = NULL WHERE user_id = ?",
                             (token, _now(), row["user_id"]))
            _end_sessions(conn, user_id=row["user_id"])   # the old password no longer works, so neither do its sign-ins
        finally:
            conn.close()
        _send_reset(row["email"], row["name"], token, _base_url(request))
        return {"ok": True}

    return router
