import ssl

from cytonn_weekly.common import http


def test_knbs_gets_the_completed_chain_and_every_other_host_the_default_check():
    assert http._verify_for("https://example.com/x") is True
    ctx = http._verify_for("https://www.knbs.or.ke/wp-content/uploads/x.pdf")
    assert isinstance(ctx, ssl.SSLContext) and ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname
    assert http._verify_for("https://knbs.or.ke/y") is ctx


def test_the_bundled_chain_holds_ye2_and_root_ye_by_x2():
    from cryptography import x509
    from pathlib import Path

    pem = (Path(http.__file__).with_name("certs") / "knbs_chain.pem").read_bytes()
    certs = x509.load_pem_x509_certificates(pem)
    names = [c.subject.rfc4514_string() for c in certs]
    assert names == ["CN=YE2,O=Let's Encrypt,C=US", "CN=Root YE,O=ISRG,C=US"]
    assert certs[1].issuer.rfc4514_string() == "CN=ISRG Root X2,O=Internet Security Research Group,C=US"
