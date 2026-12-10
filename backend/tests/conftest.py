"""Suite-wide guard: no test may read or write the real data/app.db.

(One deliberate exception: test_report_type_migration copies the file's bytes, when it
exists, to migrate the copy, and checks the original's hash is unchanged.  It never opens
the real file as a database.)

Code that takes ``db_path=None`` falls back to db._DEFAULT_DB, and the
review API (api/main.py) does unless it is given a path.  Pointing that default at a per-test temp
file means a test that forgets to pass its own path still cannot touch real data.
"""

import pytest

from cytonn_weekly import db


@pytest.fixture(autouse=True)
def fake_aws_settings(monkeypatch):
    """The review API refuses to draft in bedrock mode without a region and credentials (api.main.provider_problem).

    Every test fakes the pipeline, so placeholders let those drafts run; they also replace any real
    values from the developer's shell, so no test could spend budget even by mistake.  Tests of the
    missing-settings refusal delete them themselves.
    """
    monkeypatch.setenv("AWS_REGION", "us-east-1")
    monkeypatch.setenv("AWS_BEARER_TOKEN_BEDROCK", "not a real bearer token")   # signing with access keys needs boto3, which a test venv may lack
    for name in ("AWS_DEFAULT_REGION", "AWS_SESSION_TOKEN", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "BEDROCK_MODEL_ID"):
        monkeypatch.delenv(name, raising=False)


# Settings a developer's shell may carry, and that the Docker container always carries
# (docker-compose.yml passes the repo-root .env to it).  The suite assumes none is set:
# a test that needs one sets it itself.
_AMBIENT_SETTINGS = (
    "CYTONN_DATABASE_URL",
    "CYTONN_DATABASE_SCHEMA",
    "CYTONN_REQUIRE_POSTGRES",
    "CYTONN_LLM_PROVIDER",
    "CYTONN_HISTORY_READS",
    "CYTONN_LOCAL_MODEL",
    "CYTONN_OLLAMA_URL",
    "CYTONN_EXA_REFRESH",
    "CYTONN_LOCAL_MAX_SEARCH_RESULTS",
    "CYTONN_LOCAL_RESULT_CHARS",
    "CYTONN_LOCAL_NUM_THREAD",
    "CYTONN_LOCAL_NUM_PREDICT",
    "EXA_API_KEY",
    "CYTONN_CHAT_MODEL_ID",
    "CYTONN_CHAT_CONCURRENCY",
    "CYTONN_WEB_ORIGINS",
    "CYTONN_SMTP_HOST",
    "CYTONN_SMTP_PORT",
    "CYTONN_SMTP_USER",
    "CYTONN_SMTP_PASSWORD",
    "CYTONN_SMTP_FROM",
    "CYTONN_SUMMARY_RECIPIENTS",
    "CYTONN_SMTP_EMAIL",
    "CYTONN_APP_BASE_URL",
    "CYTONN_AUTO_DRAFT_ENABLED",
    "CYTONN_AUTO_DRAFT_POLL_MINUTES",
    "CYTONN_AUTO_MAX_RETRIES",
    "CYTONN_AUTO_RETRY_MINUTES",
    "CYTONN_AUTO_START_HOUR_FRI",
    "CYTONN_AUTO_DP_TIME_SAT",
    "CYTONN_AUTO_CUTOFF_HOUR_SAT",
    "CYTONN_AUTO_END_TIME_SAT",
    "CYTONN_INGEST_IMAP_HOST",
    "CYTONN_INGEST_IMAP_PORT",
    "CYTONN_INGEST_EMAIL",
    "CYTONN_INGEST_PASSWORD",
    "CYTONN_INGEST_MAILBOX",
    "CYTONN_INGEST_ALLOWED_SENDERS",
)


@pytest.fixture(autouse=True)
def no_ambient_settings(monkeypatch):
    """No test sees the real provider switch, search key or mail settings, so none can reach a real service."""
    for name in _AMBIENT_SETTINGS:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def default_test_provider(no_ambient_settings, monkeypatch):
    """An unset CYTONN_LLM_PROVIDER refuses every draft, so tests start with "bedrock" (the production setting, made
    valid by fake_aws_settings); a test of the refusal deletes it itself."""
    monkeypatch.setenv("CYTONN_LLM_PROVIDER", "bedrock")


@pytest.fixture(autouse=True)
def no_gather_step(monkeypatch):
    """A Bedrock run searches for sources before it drafts (api.main.gather_for), and reads each listed company's website.
    No test starts that: the step is a no-op that reports it searched.  A test of the step calls ``gather_piece`` with its own
    fake search and fetch, or puts ``gather.gather`` back with ``monkeypatch.setattr``."""
    from cytonn_weekly.common import gather

    monkeypatch.setattr(gather, "gather", lambda pieces, **_: ([], True))


@pytest.fixture(autouse=True)
def no_real_env_file(tmp_path, monkeypatch):
    """No test reads the developer's real .env: a refused search names the key .env holds (by its last four
    characters), and the API loads the file at start.  A test that needs a .env writes one and points here."""
    from cytonn_weekly import env

    monkeypatch.setattr(env, "ENV_FILE", tmp_path / "no-such.env")


@pytest.fixture(autouse=True)
def isolated_default_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "_DEFAULT_DB", tmp_path / "default_app.db")


@pytest.fixture(autouse=True)
def no_cached_parses(monkeypatch):
    """The parsed-file cache is process-wide: each test starts with it empty, so a parser a test replaces is the one used."""
    from collections import OrderedDict

    from cytonn_weekly.weekly import inputs

    monkeypatch.setattr(inputs, "_PARSED", OrderedDict())
    monkeypatch.setattr(inputs, "_INFLIGHT", {})


@pytest.fixture(autouse=True)
def no_held_postgres_connection():
    """The held PostgreSQL connection is process-wide: no test starts with the last one's, or leaves its own."""
    db.close_all()
    yield
    db.close_all()


@pytest.fixture(autouse=True)
def isolated_weekly_inputs(tmp_path, monkeypatch):
    """The weekly inputs (uploaded workbooks and reports) default to a folder under the real data
    directory; no test may read or write there, so the default is a per-test temp folder."""
    from cytonn_weekly.weekly import inputs

    monkeypatch.setattr(inputs, "_DEFAULT_ROOT", tmp_path / "inputs" / "weekly")


@pytest.fixture(autouse=True)
def isolated_sources(tmp_path, monkeypatch):
    """The sources a Bedrock draft is written from default to a folder under the real data directory; every test gets its own."""
    from cytonn_weekly.common import sources

    monkeypatch.setattr(sources, "_DEFAULT_ROOT", tmp_path / "inputs" / "sources")


@pytest.fixture(autouse=True)
def isolated_snips(tmp_path, monkeypatch):
    """The uploaded snips default to a folder under the real data directory, which a draft now reads; every test gets its own."""
    from cytonn_weekly.real_estate import snips

    monkeypatch.setattr(snips, "_DEFAULT_ROOT", tmp_path / "inputs" / "snips")


@pytest.fixture(autouse=True)
def isolated_chart_files(tmp_path, monkeypatch):
    """Chart files default to a folder under the real data directory; every test gets its own."""
    from cytonn_weekly.charts import store

    monkeypatch.setattr(store, "_DEFAULT_ROOT", tmp_path / "charts")


@pytest.fixture(autouse=True)
def no_bedrock_waiting(monkeypatch):
    """One attempt and no shared cool-off, so a test of a failed Bedrock call never sleeps; a test of the retry sets the
    variable itself and passes a fake ``sleep``."""
    from cytonn_weekly.drafting import bedrock as bedrock_provider

    monkeypatch.setenv("CYTONN_BEDROCK_RETRIES", "1")
    monkeypatch.setattr(bedrock_provider, "_cool_until", 0.0)


_LOCAL_HOSTS = ("127.0.0.1", "::1", "localhost")
_ALLOWED_HOSTS: set = set()  # host names a test module has opted into, besides loopback; empty unless one does


def _block_network() -> None:
    """No test reaches a real site, for the whole session and from every thread.

    The weekly Fixed Income and Equities builders fetch from CBK, NSE and cytonnreport.com, and
    every drafting provider calls its model over HTTP, unless a test replaces them.  A test that
    forgets to gets a refused connection (which the builders report as a source that did not
    answer), never a live request.

    It is done at the socket, because the HTTP clients differ (the fetchers use httpx; the
    Bedrock SDK brings its own transport), and it is set once, when conftest is imported, and
    never undone: a per-test patch is removed when the test ends, while a run started through
    POST /api/runs keeps working in its own thread after that.  On 2026-10-09 such a thread
    reached the model API with a placeholder key and was refused; this is what stops it.
    FastAPI's TestClient opens no socket and is unaffected; loopback stays open.
    """
    import socket

    real_connect, real_getaddrinfo = socket.socket.connect, socket.getaddrinfo

    def connect(self, address, *args, **kwargs):
        host = address[0] if isinstance(address, tuple) else address
        if host in _LOCAL_HOSTS:
            return real_connect(self, address, *args, **kwargs)
        raise ConnectionRefusedError(f"network access in a test: {address!r}")

    def getaddrinfo(host, *args, **kwargs):
        if host in _LOCAL_HOSTS or host is None or host in _ALLOWED_HOSTS:
            return real_getaddrinfo(host, *args, **kwargs)
        raise socket.gaierror(f"network access in a test: {host!r}")

    socket.socket.connect = connect
    socket.getaddrinfo = getaddrinfo


_block_network()


@pytest.fixture(scope="session")
def network_allowlist():
    """The set of host names the guard above lets through besides loopback.  Only test_postgres_smoke.py adds one,
    its own test database's host, for as long as that module runs.  (psycopg looks the host up in Python, which the
    guard refuses; the connection itself is made by libpq, which the guard cannot see.)"""
    return _ALLOWED_HOSTS


def _refuse_tbill_history():
    """The weeks-in-a-row T-bill count reads up to a year of CBK files; no test fetches them unless it supplies its own
    ``Fetchers.tbill_streak``. Done at import, like the network block, so module-scoped fixtures are covered too."""
    from cytonn_weekly.fixed_income import weekly

    def refuse(start, end, folder):
        raise LookupError("CBK's T-bill history is not fetched in tests")

    weekly.fetch_tbill_history = refuse
    weekly.fetch_tbond_history = refuse


_refuse_tbill_history()
