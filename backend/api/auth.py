"""Authentication: JWT login, invite-only signup, password reset, admin user management.

The app is invite-only: an admin seeds users (name + email), the system sends a
"set your password" email, and the user follows the link to pick a password.  Passwords
are hashed with bcrypt; sessions are stateless JWT tokens.

Routes:
    POST /api/auth/login            email + password -> JWT
    POST /api/auth/set-password     token + new password (from the invite or reset link)
    POST /api/auth/forgot-password  email -> sends a reset link
    GET  /api/auth/me               the logged-in user (from the JWT)
    GET  /api/auth/users            (admin) list all users
    POST /api/auth/users            (admin) add a user and send the invite
    DELETE /api/auth/users/{id}     (admin) remove a user
    POST /api/auth/users/{id}/resend-invite   (admin) resend the invite email
    POST /api/auth/users/{id}/reset-password  (admin) trigger a password reset for a user
"""

from __future__ import annotations

import logging
import os
import secrets
import smtplib
import threading
from datetime import datetime, timezone
from email.message import EmailMessage
from typing import Optional

import bcrypt
import jwt
import time
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, EmailStr

from cytonn_weekly import db as database

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Environment
# ---------------------------------------------------------------------------
JWT_SECRET_ENV = "CYTONN_JWT_SECRET"
SMTP_EMAIL_ENV = "CYTONN_SMTP_EMAIL"
SMTP_PASSWORD_ENV = "CYTONN_SMTP_PASSWORD"
JWT_ALGORITHM = "HS256"
JWT_EXPIRY_SECONDS = 7 * 24 * 3600  # 7 days
MAX_USERS = 12
# The browser cannot put a header on an image, a download link or the run's event stream, so the login also sets
# this HttpOnly cookie and the API accepts either the Bearer header or the cookie.  SameSite=Lax keeps other sites'
# forms and scripts from riding on it.
COOKIE_NAME = "cytonn_session"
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


def _make_token(user_id: int, email: str, role: str) -> str:
    import time
    payload = {
        "sub": user_id,
        "email": email,
        "role": role,
        "iat": int(time.time()),
        "exp": int(time.time()) + JWT_EXPIRY_SECONDS,
    }
    return jwt.encode(payload, _jwt_secret(), algorithm=JWT_ALGORITHM)


def _invite_token() -> str:
    return secrets.token_urlsafe(32)


def _send_email(to: str, subject: str, body: str) -> None:
    """Send an email via Gmail SMTP.  Runs in a background thread so the API answers at once."""
    sender = os.environ.get(SMTP_EMAIL_ENV, "").strip()
    password = os.environ.get(SMTP_PASSWORD_ENV, "").strip()
    if not sender or not password:
        log.warning("SMTP not configured: skipping email to %s", to)
        return

    def _send():
        try:
            msg = EmailMessage()
            msg["From"] = sender
            msg["To"] = to
            msg["Subject"] = subject
            msg.set_content(body)
            with smtplib.SMTP_SSL("smtp.gmail.com", 465) as smtp:
                smtp.login(sender, password)
                smtp.send_message(msg)
            log.info("email sent to %s: %s", to, subject)
        except Exception:
            log.exception("failed to send email to %s", to)

    threading.Thread(target=_send, daemon=True).start()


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
    _send_email(email, subject, body)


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
    _send_email(email, subject, body)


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
    return payload


def _set_cookie(response: Response, token: str, request: Request) -> None:
    response.set_cookie(COOKIE_NAME, token, max_age=JWT_EXPIRY_SECONDS, httponly=True, samesite="lax", path="/",
                        secure=request.headers.get("origin", "").startswith("https://"))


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

    Uses the Origin header when present (the browser sends it on every POST), then
    Referer, then falls back to the request's own URL.
    """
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
    router = APIRouter()

    # -- Login ---------------------------------------------------------------
    @router.post("/api/auth/login")
    def login(body: LoginRequest, request: Request, response: Response):
        conn = database.open_db(db_path)
        try:
            row = conn.execute("SELECT user_id, email, name, role, password_hash FROM users WHERE email = ?",
                               (body.email.strip().lower(),)).fetchone()
        finally:
            conn.close()
        if not row:
            raise HTTPException(401, "Invalid email or password")
        if not row["password_hash"]:
            raise HTTPException(401, "Password not set. Check your email for the invite link.")
        if not _check_password(body.password, row["password_hash"]):
            raise HTTPException(401, "Invalid email or password")
        token = _make_token(row["user_id"], row["email"], row["role"])
        _set_cookie(response, token, request)
        return {"token": token, "user": {"user_id": row["user_id"], "email": row["email"], "name": row["name"], "role": row["role"]}}

    @router.post("/api/auth/logout")
    def logout(response: Response):
        response.delete_cookie(COOKIE_NAME, path="/")
        return {"ok": True}

    # -- Set password (from invite or reset link) ----------------------------
    @router.post("/api/auth/set-password")
    def set_password(body: SetPasswordRequest):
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
        finally:
            conn.close()
        token = _make_token(row["user_id"], row["email"], row["role"])
        return {"token": token, "user": {"user_id": row["user_id"], "email": row["email"], "name": row["name"], "role": row["role"]}}

    # -- Forgot password -----------------------------------------------------
    @router.post("/api/auth/forgot-password")
    def forgot_password(body: ForgotPasswordRequest, request: Request):
        conn = database.open_db(db_path)
        try:
            row = conn.execute("SELECT user_id, email, name FROM users WHERE email = ?",
                               (body.email.strip().lower(),)).fetchone()
            if row:
                token = _invite_token()
                with conn.transaction():
                    conn.execute("UPDATE users SET invite_token = ?, invite_sent_at = ? WHERE user_id = ?",
                                 (token, _now(), row["user_id"]))
                _send_reset(row["email"], row["name"], token, _base_url(request))
        finally:
            conn.close()
        # Always say OK so email enumeration is not possible
        return {"ok": True}

    # -- Current user --------------------------------------------------------
    @router.get("/api/auth/me")
    def me(request: Request, response: Response, user: dict = Depends(require_auth)):
        if not request.cookies.get(COOKIE_NAME):   # a login from before the cookie existed, or a cleared cookie
            _set_cookie(response, auth_token(request), request)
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
            with conn.transaction():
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
        finally:
            conn.close()
        _send_reset(row["email"], row["name"], token, _base_url(request))
        return {"ok": True}

    return router
