import smtplib

import pytest

from api import auth, notify
from cytonn_weekly.digital_payments import delivery as dl


class FakeSmtp:
    made: list["FakeSmtp"] = []

    def __init__(self, host, port, timeout=None):
        self.host, self.port, self.calls, self.sent = host, port, [], []
        FakeSmtp.made.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def starttls(self):
        self.calls.append("starttls")

    def login(self, user, password):
        self.calls.append("login")

    def send_message(self, msg, from_addr=None, to_addrs=None):
        self.sent.append((msg["Subject"], from_addr, to_addrs))


@pytest.fixture()
def catcher(monkeypatch):
    FakeSmtp.made = []
    monkeypatch.setattr(smtplib, "SMTP", FakeSmtp)
    for k in ("CYTONN_SMTP_PORT", "CYTONN_SMTP_USER", "CYTONN_SMTP_PASSWORD", "CYTONN_SMTP_FROM", "CYTONN_SMTP_EMAIL"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("CYTONN_SMTP_HOST", "localhost")
    monkeypatch.setenv("CYTONN_SMTP_CATCHER", "1")


def test_a_notification_goes_to_the_catcher_in_the_clear(catcher):
    assert notify.send_plain_email(["a@cytonn.com"], "Hello", "body") is True
    (smtp,) = FakeSmtp.made
    assert (smtp.host, smtp.port, smtp.calls) == ("localhost", 1025, [])
    assert smtp.sent == [("Hello", "weekly@cytonn.test", ["a@cytonn.com"])]


def test_the_summary_email_goes_to_the_catcher_in_the_clear(catcher):
    settings = dl.smtp_settings()
    assert (settings.host, settings.port, settings.user, settings.catcher) == ("localhost", 1025, None, True)


def test_an_invite_uses_the_same_settings(catcher, monkeypatch):
    sent = []
    monkeypatch.setattr(auth, "send_plain_email", lambda *a, **k: sent.append(a))
    auth._send_email("new@cytonn.com", "Subject", "Body")
    import time
    for _ in range(100):
        if sent:
            break
        time.sleep(0.01)
    assert sent == [(["new@cytonn.com"], "Subject", "Body")]


def test_the_catcher_switch_is_refused_for_a_real_server(monkeypatch):
    monkeypatch.setenv("CYTONN_SMTP_HOST", "smtp.office365.com")
    monkeypatch.setenv("CYTONN_SMTP_CATCHER", "1")
    with pytest.raises(ValueError, match="local catcher only"):
        dl.smtp_settings()
    assert notify._smtp_config() is None


def test_without_the_switch_a_real_server_still_gets_starttls_and_login(monkeypatch):
    FakeSmtp.made = []
    monkeypatch.setattr(smtplib, "SMTP", FakeSmtp)
    monkeypatch.delenv("CYTONN_SMTP_CATCHER", raising=False)
    monkeypatch.setenv("CYTONN_SMTP_HOST", "smtp.office365.com")
    monkeypatch.setenv("CYTONN_SMTP_USER", "me@cytonn.com")
    monkeypatch.setenv("CYTONN_SMTP_PASSWORD", "x")
    assert notify.send_plain_email(["a@cytonn.com"], "Hello", "body") is True
    assert FakeSmtp.made[0].calls == ["starttls", "login"]
