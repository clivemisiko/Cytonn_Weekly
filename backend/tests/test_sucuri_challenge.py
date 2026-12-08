"""Tests for the Sucuri Cloudproxy JS challenge handler in common/http.py."""

from __future__ import annotations

import base64
from unittest.mock import MagicMock, patch

import httpx
import pytest

from cytonn_weekly.common.http import (
    _check_sucuri,
    _js_concat,
    _solve_sucuri,
    _sucuri_cache,
    _sucuri_lock,
    _apply_sucuri,
)


# The real challenge page CBK served on 2026-12-08, trimmed to the script.
CHALLENGE_S = (
    "aD0iZSIgKyBTdHJpbmcuZnJvbUNoYXJDb2RlKDk5KSArICJmIiArIFN0cmluZy5mcm9t"
    "Q2hhckNvZGUoOTkpICsgJzgnICsgU3RyaW5nLmZyb21DaGFyQ29kZSg0OCkgKyAnMicg"
    "KyAnYycgKyAnNicgKyAiMyIgKyBTdHJpbmcuZnJvbUNoYXJDb2RlKDU2KSArICcyJyAr"
    "IFN0cmluZy5mcm9tQ2hhckNvZGUoMTAyKSArIFN0cmluZy5mcm9tQ2hhckNvZGUoNTUp"
    "ICsgIjgiICsgJ2UnICsgJ2QnICsgJzgnICsgU3RyaW5nLmZyb21DaGFyQ29kZSg5OSkg"
    "KyAnNicgKyBTdHJpbmcuZnJvbUNoYXJDb2RlKDk3KSArICdiJyArICIwIiArICI2IiAr"
    "IFN0cmluZy5mcm9tQ2hhckNvZGUoNTMpICsgIjUiICsgU3RyaW5nLmZyb21DaGFyQ29k"
    "ZSgxMDApICsgImIiICsgU3RyaW5nLmZyb21DaGFyQ29kZSg1MykgKyAnYycgKyAnOScg"
    "KyAiNyIgKyAnJztkb2N1bWVudC5jb29raWU9J3MnKyd1JysnYycrJ3UnKydyJysnaScr"
    "J18nKydjJysnbCcrJ28nKyd1JysnZCcrJ3AnKydyJysnbycrJ3gnKyd5JysnXycrJ1Un"
    "Kyd1JysnaScrJ2QnKydfJysnMScrJ2InKydiJysnZicrJ2InKyczJysnOScrJ2MnKydj"
    "JysiPSIgKyBoICsgJztwYXRoPS87bWF4LWFnZT04NjQwMDtTYW1lU2l0ZT1MYXg7U2Vj"
    "dXJlJzsgbG9jYXRpb24ucmVsb2FkKCk7"
)

CHALLENGE_HTML = (
    b'<html><title>You are being redirected...</title>'
    b'<noscript>Javascript is required.</noscript>'
    b"<script>var s={},u,c,U,r,i,l=0,a,e=eval,w=String.fromCharCode,"
    b"sucuri_cloudproxy_js='',S='" + CHALLENGE_S.encode() + b"';"
    b"L=S.length;U=0;r='';var A='ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnop"
    b"qrstuvwxyz0123456789+/';for(u=0;u<64;u++){s[A.charAt(u)]=u;}"
    b"for(i=0;i<L;i++){c=s[S.charAt(i)];U=(U<<6)+c;l+=6;"
    b"while(l>=8){((a=(U>>>(l-=8))&0xff)||(i<(L-2)))&&(r+=w(a));}}e(r);"
    b"</script></html>"
)


EXPECTED_COOKIE_NAME = "sucuri_cloudproxy_Uuid_1bbfb39cc"
EXPECTED_COOKIE_VALUE = "ecfc802c6382f78ed8c6ab0655db5c97"


# -- _js_concat --

def test_js_concat_literals():
    assert _js_concat("'hello'") == "hello"
    assert _js_concat("'a' + 'b' + 'c'") == "abc"
    assert _js_concat('"x" + "y"') == "xy"


def test_js_concat_fromcharcode():
    assert _js_concat("String.fromCharCode(65)") == "A"
    assert _js_concat("'a' + String.fromCharCode(98) + 'c'") == "abc"


def test_js_concat_empty():
    assert _js_concat("''") == ""
    assert _js_concat("") == ""


# -- _solve_sucuri --

def test_solve_sucuri_real_challenge():
    result = _solve_sucuri(CHALLENGE_HTML)
    assert result is not None
    name, value = result
    assert name == EXPECTED_COOKIE_NAME
    assert value == EXPECTED_COOKIE_VALUE


def test_solve_sucuri_not_a_challenge():
    assert _solve_sucuri(b"<html><body>Normal page</body></html>") is None


def test_solve_sucuri_bad_base64():
    assert _solve_sucuri(b"<script>S='not!valid!base64';</script>") is None


# -- _check_sucuri --

@pytest.fixture(autouse=True)
def _clear_cache():
    """Each test starts with a clean Sucuri cache."""
    _sucuri_cache.clear()
    yield
    _sucuri_cache.clear()


def test_check_sucuri_solves_and_caches():
    client = httpx.Client()
    url = "https://centralbank.go.ke/treasury-bonds/"
    assert _check_sucuri(client, url, 307, CHALLENGE_HTML) is True
    assert "centralbank.go.ke" in _sucuri_cache
    name, value = _sucuri_cache["centralbank.go.ke"]
    assert name == EXPECTED_COOKIE_NAME
    assert value == EXPECTED_COOKIE_VALUE
    client.close()


def test_check_sucuri_ignores_non_307():
    client = httpx.Client()
    assert _check_sucuri(client, "https://example.com/", 200, b"OK") is False
    assert _sucuri_cache == {}
    client.close()


def test_apply_sucuri_sets_cached_cookie():
    with _sucuri_lock:
        _sucuri_cache["example.com"] = ("test_cookie", "test_value")
    client = httpx.Client()
    _apply_sucuri(client, "https://example.com/page")
    assert client.cookies.get("test_cookie", domain="example.com") == "test_value"
    client.close()


def test_apply_sucuri_does_nothing_without_cache():
    client = httpx.Client()
    _apply_sucuri(client, "https://example.com/page")
    assert len(client.cookies) == 0
    client.close()
