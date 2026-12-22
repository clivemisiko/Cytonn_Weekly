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
        self.messages = getattr(self, "messages", [])
        self.messages.append(msg)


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


@pytest.mark.parametrize("send, wording", [
    (auth._send_invite, ("This link is single-use. If it has expired, ask your admin to resend it.",)),
    (auth._send_reset, ("A password reset was requested", "If you did not request this, ignore this email.")),
])
def test_the_password_emails_are_styled_with_a_plain_text_fallback(catcher, monkeypatch, send, wording):
    class Now:
        def __init__(self, target, args, kwargs, daemon):
            self.start = lambda: target(*args, **kwargs)

    monkeypatch.setattr(auth.threading, "Thread", Now)
    send("new@cytonn.com", "Ann <b>", "tok-1_x", "https://weekly.cytonn.test")
    msg = FakeSmtp.made[0].messages[0]
    parts = {p.get_content_type(): p.get_content() for p in msg.walk() if not p.is_multipart()}
    link = "https://weekly.cytonn.test/set-password?token=tok-1_x"
    assert link in parts["text/plain"] and "Hi Ann <b>," in parts["text/plain"]
    assert f'href="{link}"' in parts["text/html"] and "Hi Ann &lt;b&gt;," in parts["text/html"]
    for words in wording:
        assert words in parts["text/plain"] and words in parts["text/html"]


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


def test_html_alternative_is_sent_with_agentic_buttons_only(catcher):
    html = notify.render_email_html(
        eyebrow="SECTION ASSIGNED",
        heading="Equities is assigned to you",
        period="Weekly #50.2026",
        paragraphs=("Dear Eli,", "You have been assigned Equities."),
        callout=("error", "Detail", ["bad <script> & value"]),
        buttons=(("Open Equities", "https://weekly.cytonn.com/?section=equities"),),
    )
    assert notify.send_plain_email(["eq@cytonn.com"], "Assigned", "Plain body", html=html) is True
    msg = FakeSmtp.made[0].messages[0]
    assert msg.is_multipart()
    parts = {p.get_content_type(): p.get_content() for p in msg.walk() if not p.is_multipart()}
    assert parts["text/plain"].strip() == "Plain body"
    rendered = parts["text/html"]
    assert "#006B5B" in rendered and "#F3F3F3" in rendered and "#FEFEFE" in rendered
    assert 'href="https://weekly.cytonn.com/?section=equities"' in rendered
    assert "Open Equities &rarr;</a>" in rendered
    assert "Direct link" not in rendered
    assert "&lt;script&gt; &amp; value" in rendered


def test_dispatch_email_only_forwards_html_when_sender_accepts_it():
    seen_plain = []
    notify.notify_section_assigned(
        analyst={"name": "Eli", "email": "eq@cytonn.com"},
        section_title="Equities",
        slug="equities",
        period="Weekly #50.2026",
        assigned_by="Rita",
        send_email=lambda to, subject, body: seen_plain.append((to, subject, body)) or True,
    )
    assert len(seen_plain) == 1 and "Dear Eli," in seen_plain[0][2]

    seen_html = []
    notify.notify_section_assigned(
        analyst={"name": "Eli", "email": "eq@cytonn.com"},
        section_title="Equities",
        slug="equities",
        period="Weekly #50.2026",
        assigned_by="Rita",
        send_email=lambda to, subject, body, html=None: seen_html.append(html) or True,
    )
    assert len(seen_html) == 1 and "Open Equities" in seen_html[0]
