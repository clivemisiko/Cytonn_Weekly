"""One small GET helper for the public-source fetchers (NSE, afx, CBK).

Every fetcher takes an injectable ``get`` so tests never touch the network; this
is the default.  Plain browser-like User-Agent, because some of these sites drop
requests from unknown clients.
"""

from __future__ import annotations

import base64
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Callable, Iterator
from urllib.parse import quote

import httpx

log = logging.getLogger(__name__)

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128 Safari/537.36"
TIMEOUT = 30   # one request, including its retry, never holds a draft longer than this


class NotFound(Exception):
    """The source answered, but has nothing at this address (HTTP 404, or HTML where a PDF was expected)."""


def safe_url(url: str) -> str:
    """CBK upload paths contain spaces; percent-encode them without touching the rest."""
    return quote(url, safe=":/?&=%#,+")


# ---------------------------------------------------------------------------
# Sucuri Cloudproxy JS challenge handler
#
# CBK's site sits behind Sucuri's firewall.  Scripted clients get a 307 with
# no Location header and an HTML body whose inline JS computes a cookie value,
# sets it and reloads.  A browser passes by running the JS; we parse the small
# script (string concatenation and String.fromCharCode only) and set the cookie
# ourselves, then retry.  The cookie is cached per host for the process.
# ---------------------------------------------------------------------------

_sucuri_cache: dict[str, tuple[str, str]] = {}   # host -> (cookie_name, cookie_value)
_sucuri_lock = threading.Lock()


def _js_concat(expr: str) -> str:
    """Evaluate ``"a" + String.fromCharCode(98) + 'c'`` — only literals and fromCharCode."""
    parts: list[str] = []
    for m in re.finditer(r'''["']([^"']*)["']|String\.fromCharCode\((\d+)\)''', expr):
        if m.group(2) is not None:
            parts.append(chr(int(m.group(2))))
        else:
            parts.append(m.group(1))
    return "".join(parts)


def _solve_sucuri(body: bytes) -> tuple[str, str] | None:
    """Parse Sucuri's JS challenge and return ``(cookie_name, cookie_value)``, or *None*."""
    text = body.decode("utf-8", errors="replace")
    m = re.search(r"S='([A-Za-z0-9+/=]+)'", text)
    if not m:
        return None
    try:
        js = base64.b64decode(m.group(1)).decode("utf-8")
    except Exception:
        return None
    try:
        dc = js.index("document.cookie=")
    except ValueError:
        return None
    h_part = js[:dc].rstrip("; \t\n")
    # The variable name is a single letter — h, l, or others depending on the site.
    if len(h_part) < 2 or h_part[1] != "=" or not h_part[0].isalpha():
        return None
    h_value = _js_concat(h_part[2:])
    cookie_part = js[dc + len("document.cookie="):]
    # The name is the concatenation before +"="
    for sep in ('+"="', "+\"=\"", "+'='"):
        eq = cookie_part.find(sep)
        if eq >= 0:
            break
    else:
        return None
    cookie_name = _js_concat(cookie_part[:eq])
    if not cookie_name or not h_value:
        return None
    return (cookie_name, h_value)


def _apply_sucuri(client: httpx.Client, url: str) -> None:
    """Set any cached Sucuri cookie on *client* for *url*'s host."""
    host = httpx.URL(safe_url(url)).host
    with _sucuri_lock:
        cached = _sucuri_cache.get(host)
    if cached:
        client.cookies.set(cached[0], cached[1], domain=host)


def _check_sucuri(client: httpx.Client, url: str, status: int, body: bytes) -> bool:
    """If *status* is a Sucuri 307 challenge, solve it, cache the cookie and return True (retry)."""
    if status != 307:
        return False
    solved = _solve_sucuri(body)
    if not solved:
        log.warning("Sucuri 307 on %s but the challenge could not be parsed", url)
        return False
    name, value = solved
    host = httpx.URL(safe_url(url)).host
    client.cookies.set(name, value, domain=host)
    with _sucuri_lock:
        _sucuri_cache[host] = (name, value)
    log.info("Solved Sucuri challenge for %s", host)
    return True


# knbs.or.ke sends its certificate without the intermediate that signed it (Let's Encrypt YE2), so httpx fails with "unable
# to get local issuer certificate" where a browser, which fetches the intermediate itself, passes.  The two certificates
# below (YE2, and Root YE cross-signed by ISRG Root X2, both from letsencrypt.org/certificates, checked against certifi's
# ISRG Root X2) complete the chain for that host only.  Verification stays on everywhere, KNBS included.
_EXTRA_CHAINS = {"www.knbs.or.ke": "knbs_chain.pem", "knbs.or.ke": "knbs_chain.pem"}
_chain_contexts: dict[str, Any] = {}


def _verify_for(url: str) -> Any:
    from urllib.parse import urlsplit

    name = _EXTRA_CHAINS.get(urlsplit(url).hostname or "")
    if name is None:
        return True
    if name not in _chain_contexts:
        import ssl
        from pathlib import Path

        import certifi

        ctx = ssl.create_default_context(cafile=certifi.where())
        ctx.load_verify_locations(cafile=str(Path(__file__).with_name("certs") / name))
        _chain_contexts[name] = ctx
    return _chain_contexts[name]


def _client(url: str = "") -> httpx.Client:
    # httpx times each phase, and each address a host resolves to, on its own (afx's four addresses took 4 x 60 s)
    return httpx.Client(timeout=httpx.Timeout(TIMEOUT, connect=8), follow_redirects=True, headers={"User-Agent": USER_AGENT},
                        verify=_verify_for(url))


def _capped(url: str, call: Callable[[], Any]) -> Any:
    """``call()`` within TIMEOUT seconds in all, tried a second time only if the first failed quickly."""
    deadline = time.monotonic() + TIMEOUT
    for attempt in (1, 2):
        pool = ThreadPoolExecutor(1)
        try:
            return pool.submit(call).result(max(deadline - time.monotonic(), 0.1))
        except FutureTimeout:   # ponytail: the abandoned thread ends at httpx's own timeouts
            raise httpx.ConnectTimeout(f"no answer in {TIMEOUT} s", request=httpx.Request("GET", safe_url(url))) from None
        except httpx.TransportError:
            if attempt == 2 or time.monotonic() >= deadline:
                raise
        finally:
            pool.shutdown(wait=False)
    raise AssertionError("unreachable")


def _get(client: httpx.Client, url: str) -> bytes:
    _apply_sucuri(client, url)
    resp = client.get(safe_url(url))
    if _check_sucuri(client, url, resp.status_code, resp.content):
        resp = client.get(safe_url(url))
    if resp.status_code == 404:
        raise NotFound(url)
    resp.raise_for_status()
    return resp.content


def http_get(url: str) -> bytes:
    """GET ``url`` and return the body; NotFound on 404, httpx errors for anything else."""
    def once() -> bytes:
        with _client(url) as client:
            return _get(client, url)

    return _capped(url, once)


def http_post(url: str, data: dict[str, str]) -> bytes:
    """POST a form to ``url`` and return the body: the same limits as http_get (CBK's results lists are read this way)."""
    def once() -> bytes:
        with _client(url) as client:
            _apply_sucuri(client, url)
            resp = client.post(safe_url(url), data=data)
            if _check_sucuri(client, url, resp.status_code, resp.content):
                resp = client.post(safe_url(url), data=data)
            if resp.status_code == 404:
                raise NotFound(url)
            resp.raise_for_status()
            return resp.content

    return _capped(url, once)


def http_head(url: str) -> dict[str, str]:
    """HEAD ``url``: its response headers, names in lower case (size and modification time, without the body)."""
    def once() -> dict[str, str]:
        with _client(url) as client:
            _apply_sucuri(client, url)
            resp = client.head(safe_url(url))
            if resp.status_code == 307:
                # HEAD has no body; do a GET to read and solve the challenge
                get_resp = client.get(safe_url(url))
                if _check_sucuri(client, url, get_resp.status_code, get_resp.content):
                    resp = client.head(safe_url(url))
            if resp.status_code == 404:
                raise NotFound(url)
            resp.raise_for_status()
            return {k.lower(): v for k, v in resp.headers.items()}

    return _capped(url, once)


@contextmanager
def http_session() -> Iterator[Callable[[str], bytes]]:
    """A ``get`` like http_get that keeps one connection open, for a fetcher reading many pages of one site."""
    with _client() as client:
        yield lambda url: _capped(url, lambda: _get(client, url))


def http_get_pdf(url: str) -> bytes:
    """Like http_get, but a non-PDF answer (NSE serves an HTML 404 page) is NotFound."""
    body = http_get(url)
    if not body.startswith(b"%PDF"):
        raise NotFound(url)
    return body


TIMEOUT_ERRORS = (httpx.TimeoutException, TimeoutError)
NETWORK_ERRORS = (httpx.HTTPError, OSError)   # what a real connection problem raises; anything else is unexpected


class TooLarge(Exception):
    """The body is longer than the limit the caller set; nothing past it was read."""


@dataclass(frozen=True)
class Reply:
    """One HTTP answer, not followed anywhere: the status, the headers (names in lower case) and the body."""

    status: int
    headers: dict[str, str]
    body: bytes


def http_get_once(url: str, *, max_bytes: int, timeout: float = 20.0) -> Reply:
    """GET ``url`` once: no redirect is followed (the caller checks where it leads), the body stops at ``max_bytes``
    (TooLarge), and any status is an answer, not an error.  Network errors propagate."""
    with httpx.Client(timeout=timeout, follow_redirects=False, headers={"User-Agent": USER_AGENT}) as client:
        with client.stream("GET", safe_url(url)) as resp:
            headers = {k.lower(): v for k, v in resp.headers.items()}
            declared = headers.get("content-length", "")   # absent on a chunked reply: then only the body's own length counts
            if declared.isdigit() and int(declared) > max_bytes:
                raise TooLarge(url)
            body = bytearray()
            for chunk in resp.iter_bytes():
                body += chunk
                if len(body) > max_bytes:
                    raise TooLarge(url)
            return Reply(resp.status_code, headers, bytes(body))
