import threading

import bcrypt
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from starlette.requests import Request

from api import auth, signin_limit
from cytonn_weekly import db as database
from tests.test_auth import PW, env  # noqa: F401 - two accounts, admin@x.com and ana@x.com, on a temp database

OFFICE, STRANGER, BALANCER = "41.90.10.20", "102.68.30.40", "34.209.139.73"


@pytest.fixture(autouse=True)
def one_proxy_of_our_own(monkeypatch):
    monkeypatch.setenv(signin_limit.FRONT_PROXIES_ENV, "none")


@pytest.fixture(autouse=True)
def quick_hashing(monkeypatch):
    """The cheapest bcrypt, because these tests try some three hundred passwords."""
    quick = lambda password: bcrypt.hashpw(password.encode(), bcrypt.gensalt(4)).decode()
    monkeypatch.setattr(auth, "_hash_password", quick)
    monkeypatch.setattr(auth, "_NO_ACCOUNT_HASH", quick("nobody's password"))


@pytest.fixture
def clock(monkeypatch):
    now = {"t": 1_800_000_000.0}
    monkeypatch.setattr(signin_limit.time, "time", lambda: now["t"])
    return now


def post(client, path, body, address=OFFICE, cookies=False):
    if not cookies:
        client.cookies.clear()
    return client.post(path, json=body, headers={"X-Forwarded-For": address} if address else {})


def sign_in(client, password="wrong", email="ana@x.com", address=OFFICE, cookies=False):
    return post(client, "/api/auth/login", {"email": email, "password": password}, address, cookies)


def seen(peer, *forwarded):
    headers = [(b"x-forwarded-for", f.encode()) for f in forwarded]
    return signin_limit.visitor_address(Request({"type": "http", "client": (peer, 1) if peer else None, "headers": headers}))


# --- the visitor's address ----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("peer, forwarded, address", [
    ("172.18.0.1", ["41.90.10.20"], "41.90.10.20"),                          # one proxy in front
    ("172.18.0.5", ["41.90.10.20, 172.18.0.9"], "41.90.10.20"),              # two of our own proxies
    ("172.18.0.1", ["8.8.8.8, 41.90.10.20"], "41.90.10.20"),                 # the visitor typed the first one
    ("172.18.0.1", ["8.8.8.8", "41.90.10.20"], "41.90.10.20"),               # ... as a header of its own
    ("41.90.10.20", ["8.8.8.8"], "41.90.10.20"),                             # no proxy: the header is not read
    ("172.18.0.1", [], ""), ("172.18.0.1", ["unknown, 10.0.0.3"], ""), ("testclient", [], ""), (None, [], ""),
    ("172.18.0.1", ["2c0f:fe38:2100:1:aaaa::1"], "2c0f:fe38:2100:1::/64"),   # one line holds a whole /64
    ("::ffff:41.90.10.20", [], "41.90.10.20"),
])
def test_the_address_is_the_one_our_own_proxy_wrote(peer, forwarded, address):
    assert seen(peer, *forwarded) == address


@pytest.mark.parametrize("forwarded, address", [
    (f"{OFFICE}, {BALANCER}", OFFICE),
    (f"8.8.8.8, {OFFICE}, {BALANCER}", OFFICE),          # the visitor typed the first one
    (f"{OFFICE}, {STRANGER}", STRANGER),                 # someone going round the balancer cannot pass for the office
    (f"{OFFICE}, {BALANCER}, {STRANGER}", STRANGER),     # ... nor by typing the balancer's address too
    (BALANCER, ""),                                      # the balancer does not say who it is speaking for
    (f"{OFFICE}, unknown, {BALANCER}", ""),              # nothing before an entry that does not read is used
])
def test_behind_a_named_load_balancer_the_address_is_the_one_it_wrote(monkeypatch, forwarded, address):
    monkeypatch.setenv(signin_limit.FRONT_PROXIES_ENV, BALANCER)
    assert seen("172.18.0.1", forwarded) == address


@pytest.mark.parametrize("stated", [None, "", "  ", "34.209.139", f"{BALANCER}, lb.example"])
def test_the_header_is_not_used_until_the_front_proxies_are_known(monkeypatch, stated):
    monkeypatch.delenv(signin_limit.FRONT_PROXIES_ENV)
    if stated is not None:
        monkeypatch.setenv(signin_limit.FRONT_PROXIES_ENV, stated)
    assert seen("172.18.0.1", f"{OFFICE}, {BALANCER}") == ""
    assert seen(OFFICE, "8.8.8.8") == OFFICE             # a direct connection is still known


def test_behind_an_unnamed_load_balancer_guesses_do_not_hold_up_the_team(env, clock, monkeypatch):
    monkeypatch.delenv(signin_limit.FRONT_PROXIES_ENV)
    client, _ = env
    everyone = f"{OFFICE}, {BALANCER}"
    for n in range(40):                                  # past every limit an address has
        assert sign_in(client, email=f"p{n}@x.com", address=everyone).status_code == 401
    assert [sign_in(client, address=everyone).status_code for _ in range(21)] == [401] * 20 + [429]
    assert sign_in(client, PW, "admin@x.com", address=everyone).status_code == 200
    for n in range(12):
        assert post(client, "/api/auth/forgot-password", {"email": f"p{n}@x.com"}, everyone).status_code == 200


# --- the waits ----------------------------------------------------------------------------------------------------------

def test_five_mistakes_are_free_then_the_waits_double_to_fifteen_minutes(env, clock):
    client, _ = env
    assert [sign_in(client).status_code for _ in range(5)] == [401] * 5
    waits = []
    for _ in range(8):
        res = sign_in(client, PW)      # even the right password waits, or a guesser would learn it was right
        assert res.status_code == 429
        waits.append(int(res.headers["retry-after"]))
        clock["t"] += waits[-1]
        assert sign_in(client).status_code == 401
    assert waits == [30, 60, 120, 240, 480, 900, 900, 900]


def test_the_message_says_when_to_try_again_and_trying_early_does_not_lengthen_it(env, clock):
    client, _ = env
    for _ in range(5):
        sign_in(client)
    assert sign_in(client).json()["detail"] == "Too many sign-in attempts. Try again in 30 seconds."
    clock["t"] += 20
    for _ in range(10):
        assert sign_in(client).json()["detail"] == "Too many sign-in attempts. Try again in 10 seconds."
    clock["t"] += 10
    assert sign_in(client, PW).status_code == 200
    assert sign_in(client).status_code == 401      # the right password forgot the mistakes


def test_the_count_is_kept_in_the_database_so_a_restart_does_not_clear_it(env, clock):
    from api.main import create_app
    client, db = env
    for _ in range(5):
        sign_in(client)
    assert sign_in(TestClient(create_app(db, load_dotenv=False))).status_code == 429
    conn = database.open_db(db)
    try:
        kept = str([tuple(r) for r in conn.execute("SELECT attempt, key, at FROM signin_attempts").fetchall()])
    finally:
        conn.close()
    assert "ana@x.com" not in kept and OFFICE not in kept
    clock["t"] += signin_limit.WINDOW_SECONDS + 1
    assert sign_in(client, PW).status_code == 200


def test_attempts_sent_at_the_same_moment_cannot_all_get_in(env):
    _, db = env
    got = []

    def one():
        try:
            signin_limit.claim(db, {"account a": 5}, "sign-in attempts")
            got.append(200)
        except HTTPException as exc:
            got.append(exc.status_code)

    threads = [threading.Thread(target=one) for _ in range(12)]
    [t.start() for t in threads], [t.join() for t in threads]
    assert sorted(got) == [200] * 5 + [429] * 7


# --- who has to wait ------------------------------------------------------------------------------------------------------

def test_one_persons_mistakes_do_not_stop_a_colleague_at_the_same_address(env, clock):
    client, _ = env
    for _ in range(5):
        sign_in(client)
    assert sign_in(client).status_code == 429
    assert sign_in(client, PW, "admin@x.com").status_code == 200


def test_a_stranger_guessing_does_not_keep_the_analyst_out(env, clock):
    client, _ = env
    for _ in range(5):
        sign_in(client, address=STRANGER)
    assert sign_in(client, address=STRANGER).status_code == 429
    assert sign_in(client, PW).status_code == 200            # from another address, on a browser never used before


def test_a_browser_that_has_signed_in_before_is_not_held_up_by_guesses_from_many_addresses(env, clock):
    client, _ = env
    assert sign_in(client, PW).status_code == 200
    known = client.cookies.get(auth.KNOWN_COOKIE, path="/api/auth")
    codes = [sign_in(client, address=f"102.68.{n}.1").status_code for n in range(1, 25)]
    assert codes == [401] * 20 + [429] * 4                     # changing address does not get round the account's own limit
    assert sign_in(client, PW).status_code == 429              # a new browser waits, at most 15 minutes ...
    client.cookies.clear()
    client.cookies.set(auth.KNOWN_COOKIE, known, path="/api/auth")
    assert sign_in(client, PW, cookies=True).status_code == 200     # ... the analyst's own does not
    client.cookies.clear()
    client.cookies.set(auth.KNOWN_COOKIE, known, path="/api/auth")
    assert sign_in(client, PW, "admin@x.com", cookies=True).status_code == 200   # it is no pass for another account


def test_a_known_browser_has_a_limit_of_its_own(env, clock):
    client, _ = env
    sign_in(client, PW)
    assert [sign_in(client, cookies=True).status_code for _ in range(6)] == [401] * 5 + [429]


def test_the_known_browser_cookie_is_not_a_login(env, monkeypatch):
    client, _ = env
    sign_in(client, PW)
    known = client.cookies.get(auth.KNOWN_COOKIE, path="/api/auth")
    client.cookies.clear()
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {known}"}).status_code == 401


def test_someone_already_signed_in_gets_the_cookie_without_signing_in_again(env):
    client, _ = env
    token = sign_in(client, PW).json()["token"]
    client.cookies.clear()
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 200
    assert client.cookies.get(auth.KNOWN_COOKIE, path="/api/auth")


def test_trying_many_accounts_from_one_address_is_slowed(env, clock):
    client, _ = env
    codes = [sign_in(client, email=f"p{n}@x.com", address=STRANGER).status_code for n in range(31)]
    assert codes == [401] * 30 + [429]


def test_with_no_address_only_the_accounts_own_large_limit_applies(env, clock):
    client, _ = env
    assert [sign_in(client, address=None).status_code for _ in range(21)] == [401] * 20 + [429]


# --- nothing says whether an account exists -------------------------------------------------------------------------------

def test_every_refusal_reads_the_same_whether_or_not_the_account_exists(env, clock, monkeypatch):
    client, db = env
    conn = database.open_db(db)
    with conn.transaction():
        conn.execute("UPDATE users SET password_hash = NULL WHERE email = ?", ("admin@x.com",))
    conn.close()
    checked = []
    real = auth._check_password
    monkeypatch.setattr(auth, "_check_password", lambda p, h: checked.append(h) or real(p, h))
    people = ("ana@x.com", "admin@x.com", "nobody@x.com")       # an account, one with no password yet, no account
    for _ in range(6):
        answers = [sign_in(client, email=e, address=f"41.90.10.{n}") for n, e in enumerate(people, 20)]
        assert len({(a.status_code, a.text) for a in answers}) == 1
    assert answers[0].status_code == 429 and len(checked) == 15   # a password is worked through for each, account or not
    for _ in range(4):
        answers = [post(client, "/api/auth/forgot-password", {"email": e}, f"41.90.10.{n}") for n, e in enumerate(people, 30)]
        assert len({(a.status_code, a.text) for a in answers}) == 1
    assert answers[0].status_code == 429


# --- reset links ------------------------------------------------------------------------------------------------------------

def test_reset_emails_are_limited_and_one_still_goes(env, clock, monkeypatch):
    client, _ = env
    sent = []
    monkeypatch.setattr(auth, "_send_reset", lambda *a: sent.append(a))
    codes = [post(client, "/api/auth/forgot-password", {"email": "ana@x.com"}).status_code for _ in range(5)]
    assert codes == [200] * 3 + [429] * 2 and len(sent) == 3


def test_a_reset_link_goes_to_the_configured_address_whatever_the_request_says(env, monkeypatch):
    client, _ = env
    links = []
    monkeypatch.setattr(auth, "_send_reset", lambda email, name, token, base: links.append(base))
    ask = lambda: client.post("/api/auth/forgot-password", json={"email": "ana@x.com"}, headers={"Origin": "https://elsewhere.example"})
    monkeypatch.setenv("CYTONN_APP_BASE_URL", "https://weekly.example/")
    ask()
    monkeypatch.delenv("CYTONN_APP_BASE_URL")
    ask()
    assert links == ["https://weekly.example", "https://elsewhere.example"]   # with none configured, as before
