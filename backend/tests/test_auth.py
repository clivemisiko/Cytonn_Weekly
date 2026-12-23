"""Login, the session cookie, the admin routes and the CYTONN_REQUIRE_AUTH gate on every other /api route."""

from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from api import auth
from api.main import create_app
from cytonn_weekly import db as database

PW = "correct-horse-1"


@pytest.fixture
def env(monkeypatch, tmp_path):
    monkeypatch.setenv("CYTONN_JWT_SECRET", "test-secret-" + "x" * 32)
    monkeypatch.delenv("CYTONN_REQUIRE_AUTH", raising=False)
    monkeypatch.delenv("CYTONN_SMTP_EMAIL", raising=False)   # no invite email is ever sent from a test
    monkeypatch.setattr(auth, "_send_email", lambda *a, **k: None)
    auth._active.clear()
    db = tmp_path / "app.db"
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    conn = database.open_db(db)
    try:
        with conn.transaction():
            for email, name, role in (("admin@x.com", "Ada Admin", "admin"), ("ana@x.com", "Ana Analyst", "analyst")):
                conn.insert("INSERT INTO users (email, name, role, password_hash, password_set_at, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                            (email, name, role, auth._hash_password(PW), now, now), "user_id")
    finally:
        conn.close()
    return TestClient(create_app(db, load_dotenv=False)), db


def login(client, email="ana@x.com", password=PW):
    return client.post("/api/auth/login", json={"email": email, "password": password})


def test_the_gate_is_off_unless_the_switch_is_set(env):
    client, _ = env
    assert client.get("/api/config").status_code == 200


def test_login_returns_a_token_and_sets_an_httponly_lax_cookie(env):
    client, _ = env
    res = login(client)
    assert res.status_code == 200, res.text
    assert res.json()["user"]["email"] == "ana@x.com" and res.json()["token"]
    cookie = res.headers["set-cookie"].lower()
    assert "cytonn_session=" in cookie and "httponly" in cookie and "samesite=lax" in cookie


def test_a_wrong_password_and_an_unknown_email_get_the_same_refusal(env):
    client, _ = env
    a, b = login(client, password="wrong-password"), login(client, email="nobody@x.com")
    assert a.status_code == b.status_code == 401 and a.json() == b.json()


def test_a_user_with_no_password_yet_cannot_sign_in(env):
    client, db = env
    conn = database.open_db(db)
    with conn.transaction():
        conn.execute("UPDATE users SET password_hash = NULL WHERE email = ?", ("ana@x.com",))
    conn.close()
    assert login(client).status_code == 401


def test_with_the_switch_on_every_api_route_needs_a_login_except_health_and_the_auth_routes(env, monkeypatch):
    client, _ = env
    monkeypatch.setenv("CYTONN_REQUIRE_AUTH", "1")
    assert client.get("/api/config").status_code == 401
    assert client.get("/api/reviews/latest").status_code == 401
    assert client.get("/api/health").status_code == 200
    assert login(client).status_code == 200
    assert client.post("/api/auth/forgot-password", json={"email": "nobody@x.com"}).status_code == 200


def test_a_bearer_token_or_the_cookie_gets_in(env, monkeypatch):
    client, _ = env
    monkeypatch.setenv("CYTONN_REQUIRE_AUTH", "1")
    token = login(client).json()["token"]
    client.cookies.clear()
    assert client.get("/api/config", headers={"Authorization": f"Bearer {token}"}).status_code == 200
    client.cookies.clear()
    assert client.get("/api/config").status_code == 401
    client.cookies.set("cytonn_session", token)
    assert client.get("/api/config").status_code == 200   # what an image, a download or the run stream sends


def test_a_garbage_or_expired_token_is_refused(env, monkeypatch):
    client, _ = env
    monkeypatch.setenv("CYTONN_REQUIRE_AUTH", "1")
    assert client.get("/api/config", headers={"Authorization": "Bearer nonsense"}).status_code == 401
    monkeypatch.setattr(auth, "SESSION_REMEMBER_SECONDS", -10)
    token = login(client).json()["token"]
    client.cookies.clear()
    assert client.get("/api/config", headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_a_removed_user_loses_access_at_once(env, monkeypatch):
    client, db = env
    monkeypatch.setenv("CYTONN_REQUIRE_AUTH", "1")
    token = login(client).json()["token"]
    h = {"Authorization": f"Bearer {token}"}
    assert client.get("/api/config", headers=h).status_code == 200
    conn = database.open_db(db)
    with conn.transaction():
        conn.execute("DELETE FROM users WHERE email = ?", ("ana@x.com",))
    conn.close()
    auth._active.clear()   # the one-minute memory of "still exists" would otherwise let the next minute through
    assert client.get("/api/config", headers=h).status_code == 401


def test_logout_clears_the_cookie(env):
    client, _ = env
    login(client)
    res = client.post("/api/auth/logout")
    assert res.status_code == 200 and "cytonn_session=" in res.headers["set-cookie"].lower()
    assert 'max-age=0' in res.headers["set-cookie"].lower() or "expires=" in res.headers["set-cookie"].lower()


def test_me_needs_a_login_and_returns_the_user(env):
    client, _ = env
    client.cookies.clear()
    assert client.get("/api/auth/me").status_code == 401
    token = login(client).json()["token"]
    res = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert res.json()["email"] == "ana@x.com" and res.json()["role"] == "analyst"


def test_the_user_routes_are_admin_only(env):
    client, _ = env
    analyst = login(client).json()["token"]
    client.cookies.clear()
    assert client.get("/api/auth/users", headers={"Authorization": f"Bearer {analyst}"}).status_code == 403
    admin = login(client, "admin@x.com").json()["token"]
    client.cookies.clear()
    res = client.get("/api/auth/users", headers={"Authorization": f"Bearer {admin}"})
    assert res.status_code == 200 and {u["email"] for u in res.json()["users"]} == {"admin@x.com", "ana@x.com"}


def test_an_admin_adds_a_user_who_sets_a_password_and_signs_in(env, monkeypatch):
    client, _ = env
    sent = []
    monkeypatch.setattr(auth, "_send_invite", lambda email, name, token, base: sent.append(token))
    admin = login(client, "admin@x.com").json()["token"]
    h = {"Authorization": f"Bearer {admin}"}
    res = client.post("/api/auth/users", headers=h, json={"email": "New@X.com", "name": "New Person", "role": "analyst"})
    assert res.status_code == 201 and res.json()["email"] == "new@x.com" and len(sent) == 1
    assert client.post("/api/auth/users", headers=h, json={"email": "new@x.com", "name": "Dup", "role": "analyst"}).status_code == 409
    assert client.post("/api/auth/set-password", json={"token": sent[0], "password": "short"}).status_code == 422
    assert client.post("/api/auth/set-password", json={"token": sent[0], "password": "a-good-password"}).status_code == 200
    assert client.post("/api/auth/set-password", json={"token": sent[0], "password": "a-good-password"}).status_code == 400   # single use
    assert login(client, "new@x.com", "a-good-password").status_code == 200


def test_the_seat_limit_and_self_removal_are_refused(env, monkeypatch):
    client, _ = env
    monkeypatch.setattr(auth, "_send_invite", lambda *a: None)
    monkeypatch.setattr(auth, "MAX_USERS", 2)
    admin = login(client, "admin@x.com").json()
    h = {"Authorization": f"Bearer {admin['token']}"}
    assert client.post("/api/auth/users", headers=h, json={"email": "c@x.com", "name": "C", "role": "analyst"}).status_code == 409
    assert client.delete(f"/api/auth/users/{admin['user']['user_id']}", headers=h).status_code == 409


def test_signing_out_ends_the_session_on_the_server_even_for_a_copied_token(env, monkeypatch):
    client, _ = env
    monkeypatch.setenv("CYTONN_REQUIRE_AUTH", "1")
    token = login(client).json()["token"]
    h = {"Authorization": f"Bearer {token}"}
    assert client.get("/api/config", headers=h).status_code == 200
    assert client.post("/api/auth/logout", headers=h).status_code == 200
    client.cookies.clear()
    assert client.get("/api/config", headers=h).status_code == 401   # the token itself has not expired


def test_keep_me_signed_in_sets_a_lasting_cookie_and_leaving_it_unticked_a_browser_session_cookie(env):
    client, _ = env
    kept = login(client)
    assert "max-age=" in kept.headers["set-cookie"].lower() and kept.json()["expires_in"] == auth.SESSION_REMEMBER_SECONDS
    client.cookies.clear()
    short = client.post("/api/auth/login", json={"email": "ana@x.com", "password": PW, "remember": False})
    login_cookie = next(c for c in short.headers.get_list("set-cookie") if c.startswith(auth.COOKIE_NAME))   # not the known-browser one
    assert "max-age" not in login_cookie.lower() and short.json()["expires_in"] == auth.SESSION_SHORT_SECONDS


def test_sign_out_everywhere_ends_every_session_of_that_user_only(env, monkeypatch):
    client, _ = env
    monkeypatch.setenv("CYTONN_REQUIRE_AUTH", "1")
    a = login(client).json()["token"]
    b = login(client).json()["token"]
    other = login(client, "admin@x.com").json()["token"]
    ha, hb, ho = ({"Authorization": f"Bearer {t}"} for t in (a, b, other))
    assert [s["this_one"] for s in client.get("/api/auth/sessions", headers=ha).json()["sessions"]].count(True) == 1
    assert client.post("/api/auth/logout-all", headers=ha).status_code == 200
    client.cookies.clear()
    assert client.get("/api/config", headers=ha).status_code == 401
    assert client.get("/api/config", headers=hb).status_code == 401
    assert client.get("/api/config", headers=ho).status_code == 200


def test_a_new_password_signs_out_the_old_sessions(env, monkeypatch):
    client, db = env
    monkeypatch.setenv("CYTONN_REQUIRE_AUTH", "1")
    token = login(client).json()["token"]
    h = {"Authorization": f"Bearer {token}"}
    conn = database.open_db(db)
    with conn.transaction():
        conn.execute("UPDATE users SET invite_token = 'reset-me' WHERE email = 'ana@x.com'")
    conn.close()
    assert client.post("/api/auth/set-password", json={"token": "reset-me", "password": "another-password"}).status_code == 200
    client.cookies.clear()
    assert client.get("/api/config", headers=h).status_code == 401
