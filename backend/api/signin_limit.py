from __future__ import annotations

import hashlib
import ipaddress
import math
import secrets
import threading
import time
from typing import Mapping

from fastapi import HTTPException, Request

from cytonn_weekly import db as database

WINDOW_SECONDS = 24 * 3600   # an attempt older than this no longer counts
FIRST_WAIT_SECONDS = 30      # the wait once the free attempts are used; it doubles with each failed attempt after that
LONGEST_WAIT_SECONDS = 15 * 60
# Failed attempts in the window before any wait. A mistyped password meets the small ones, and only for the person typing. The
# large ones are for someone guessing from many addresses, or trying many accounts from one.
FREE_HERE = 5
FREE_ACCOUNT = 20
FREE_ADDRESS = 30
FREE_RESETS = 3
FREE_RESETS_ADDRESS = 10

# ponytail: one lock per process. The api and the assistant share the table but not the lock, so two attempts landing on both in
# the same instant can each pass; use a database lock if that ever matters.
_lock = threading.Lock()


def _public(text: str) -> str:
    """The address if it is a public one, else "".  An IPv6 visitor is known by its /64, because one line holds a whole /64."""
    try:
        ip = ipaddress.ip_address(text.strip())
    except ValueError:
        return ""
    ip = getattr(ip, "ipv4_mapped", None) or ip
    if not ip.is_global:
        return ""
    return str(ipaddress.ip_network((ip, 64), strict=False)) if ip.version == 6 else str(ip)


def visitor_address(request: Request) -> str:
    """The visitor's public address, or "" when it cannot be told.

    Someone reaching the app directly is known by the connection itself and the header is not read. Behind our own proxy the
    connection is a private address, and each proxy adds the address it saw to the END of X-Forwarded-For: the last public
    one was written by our proxy, and everything before it could have been typed by the visitor, so it is never used."""
    peer = request.client.host if request.client else ""
    if direct := _public(peer):
        return direct
    hops = ",".join(request.headers.getlist("x-forwarded-for")).split(",")
    return next((a for a in map(_public, reversed(hops)) if a), "")


def _hashed(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()   # so the table holds no email or address


def _wait(count: int, last: float, free: int, now: float) -> float:
    if count < free:
        return 0
    return last + min(LONGEST_WAIT_SECONDS, FIRST_WAIT_SECONDS * 2 ** min(count - free, 10)) - now


def claim(db_path, keys: Mapping[str, int], what: str) -> str:
    """Count one attempt against each key (key: its free attempts) and return its id, or raise 429 saying when to try again.

    The attempt is counted before the password is looked at, so many sent at once cannot all slip through; ``succeeded``
    takes it back. An attempt that is refused is not counted, so trying during a wait never makes it longer."""
    now, attempt = time.time(), secrets.token_hex(16)
    free = {_hashed(k): n for k, n in keys.items()}
    with _lock:
        conn = database.open_db(db_path)
        try:
            with conn.transaction():
                conn.execute("DELETE FROM signin_attempts WHERE at < ?", (now - WINDOW_SECONDS,))
                rows = conn.execute(f"SELECT key, COUNT(*) AS n, MAX(at) AS last FROM signin_attempts WHERE key IN "
                                    f"({', '.join('?' * len(free))}) GROUP BY key", tuple(free)).fetchall()
                wait = max((_wait(r["n"], r["last"], free[r["key"]], now) for r in rows), default=0)
                if wait <= 0:
                    for key in free:
                        conn.execute("INSERT INTO signin_attempts (attempt, key, at) VALUES (?, ?, ?)", (attempt, key, now))
        finally:
            conn.close()
    if wait > 0:
        seconds = math.ceil(wait)
        minutes = -(-seconds // 60)
        when = f"{seconds} seconds" if seconds < 60 else f"{minutes} minute{'s' if minutes > 1 else ''}"
        raise HTTPException(429, f"Too many {what}. Try again in {when}.", headers={"Retry-After": str(seconds)})
    return attempt


def succeeded(conn, attempt: str, clear: str) -> None:
    """The password was right: this attempt does not count, and ``clear``'s earlier mistakes are forgotten."""
    with conn.transaction():
        conn.execute("DELETE FROM signin_attempts WHERE attempt = ? OR key = ?", (attempt, _hashed(clear)))
