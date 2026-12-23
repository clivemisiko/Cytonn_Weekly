from __future__ import annotations

import json
from collections import deque
import logging
import os
import re
import shutil
import sqlite3
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from email.utils import parseaddr
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional

HERE = Path(__file__).resolve().parent
# Set before the engine is imported: paths.py reads CYTONN_DATA_DIR at import.  This app keeps its own data folder and its own
# SQLite file, so the main tool's uploads, reviews and database are never touched, and it never writes to the hosted database
# whatever .env says.
os.environ.setdefault("CYTONN_DATA_DIR", str(HERE / "data"))
if os.environ.get("CYTONN_AGENTIC_SHARED_DB") != "1":   # only the server's compose sets this, to share the main tool's accounts
    os.environ["CYTONN_DATABASE_URL"] = ""
    os.environ["CYTONN_REQUIRE_POSTGRES"] = "0"
sys.path.insert(0, str(HERE.parent / "backend" / "src"))
sys.path.insert(0, str(HERE))

import httpx  # noqa: E402
from fastapi import FastAPI, HTTPException, Request  # noqa: E402
from fastapi.responses import RedirectResponse, FileResponse, JSONResponse, Response  # noqa: E402
from fastapi.concurrency import run_in_threadpool  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402

from cytonn_weekly import auto_store, env, paths, report_sections, sections  # noqa: E402
from cytonn_weekly.agent import read_tools  # noqa: E402
from cytonn_weekly.agent.tools import ToolContext  # noqa: E402
from cytonn_weekly.charts import store as chart_store  # noqa: E402
from cytonn_weekly.charts import store_series  # noqa: E402
from cytonn_weekly.weekly import chart_uploads  # noqa: E402
from cytonn_weekly.common.run_events import (SOURCE_FAILED, SOURCE_FINISHED, SOURCE_STARTED, EventLog, current_observer,  # noqa: E402
                                              emit, review_counts, user_message)
from cytonn_weekly.digital_payments.delivery import is_dev_mode_review  # noqa: E402
from cytonn_weekly.drafting import bedrock, factory, local  # noqa: E402
from cytonn_weekly.fixed_income import epra_prices, tbond_prospectus  # noqa: E402
from cytonn_weekly.fixed_income import weekly as fixed_income  # noqa: E402
from cytonn_weekly.fixed_income.net_borrowing import ResultsCache  # noqa: E402
from cytonn_weekly.history import importer, reserves, tbills  # noqa: E402
from cytonn_weekly.history import weekly as history_weekly  # noqa: E402
from cytonn_weekly.real_estate import snips as snip_store  # noqa: E402
from cytonn_weekly.report_sections import DraftContext  # noqa: E402
from cytonn_weekly.report_types import WEEKLY, normalize_period  # noqa: E402
from cytonn_weekly.review import store as review_store  # noqa: E402
from cytonn_weekly.review.model import APPROVED, REJECTED, FLAGGED, NOT_AUTO_VERIFIED  # noqa: E402
from cytonn_weekly.weekly import analyst, cbk_bulletin, fetched_items, sentence_edit  # noqa: E402
from cytonn_weekly.weekly import export as weekly_export  # noqa: E402
from cytonn_weekly.weekly import inputs as weekly_inputs  # noqa: E402
from cytonn_weekly.weekly.prose import fetch_week_bulletin, join_names  # noqa: E402
from cytonn_weekly.weekly.week import Week, day_text  # noqa: E402
from cytonn_weekly.weekly.workbook import Workbook  # noqa: E402
from cytonn_weekly import env  # noqa: E402
from cytonn_weekly.common import gather as source_gather  # noqa: E402
from cytonn_weekly.common import sources as source_store  # noqa: E402
from cytonn_weekly.focus import review_run as focus_engine  # noqa: E402
from cytonn_weekly.focus.review_run import clean_sections, clean_topic  # noqa: E402
from cytonn_weekly.source_pieces import pieces_for  # noqa: E402

import mmf  # noqa: E402
import notices  # noqa: E402
import review_chat  # noqa: E402
import accounts  # noqa: E402
import activity  # noqa: E402
import auto  # noqa: E402
import edited  # noqa: E402
import triage  # noqa: E402
from wording import plain, without_command  # noqa: E402
from api import inbox_ingest  # noqa: E402
from api.draft_slot import draft_concurrency, draft_queue_max  # noqa: E402
from api.scheduler import late_files, mark_opened, missing_sources, sent_files  # noqa: E402
from accounts import assignment_friday  # noqa: E402

log = logging.getLogger("agentic")

DATA = paths.DATA_DIR
DB = DATA / "agentic.db"
ROOT = DATA / "inputs" / "weekly"
SNIPS = DATA / "inputs" / "snips"
EXPORTS = DATA / "exports"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
MAX_HISTORY = 800_000   # one conversation's saved page, in characters
MAX_UPLOAD = 30 * 1024 * 1024   # the main API's limit

# The five sections the assistant drafts, in the issue's order.  "fetches" is what the engine reads by itself for each one.
SECTIONS: dict[str, dict[str, Any]] = {
    "fixed_income": {"title": "Fixed Income", "icon": "trend",
                     "blurb": "T-bills, T-bonds, money markets, Eurobonds and government borrowing.",
                     "fetches": ["CBK Weekly Bulletin", "CBK auction results and daily rates",
                                 "Interbank, remittances and Eurobond tables from CBK"]},
    "equities": {"title": "Equities", "icon": "bars",
                 "blurb": "NSE indices, turnover, foreign flows, movers and the banks and insurers.",
                 "fetches": ["NSE daily price list", "CBK exchange rates", "Listed banks' and insurers' own websites"]},
    "real_estate": {"title": "Real Estate", "icon": "home",
                    "blurb": "Sector news from your snips, plus the NSE Ibuka REITs.",
                    "fetches": ["NSE Ibuka REIT prices"]},
    "digital_payments": {"title": "Digital Payments", "icon": "card",
                         "blurb": "The payments stocks table, four highlights and the outlook.",
                         "fetches": ["Prices and forward P/E from Yahoo Finance", "Company investor-relations pages"]},
    "focus": {"title": "Focus of the Week", "icon": "target",
              "blurb": "The team's structure and research notes on your topic. You write the text.",
              "fetches": ["Research on each section of your topic", "The carried disclaimer"]},
}


# --- error cards ------------------------------------------------------------------------------------------------------
# Every failure the screen shows is one card: what happened, why, what to do, and buttons.  Written here, never a traceback.

def card(title: str, why: str, fix: list[str], *, tone: str = "error", command: str = "",
         actions: Optional[list[dict[str, str]]] = None) -> dict[str, Any]:
    return {"title": title, "why": why, "fix": fix, "tone": tone, "command": command, "actions": actions or []}


def refuse(status: int, c: dict[str, Any]) -> HTTPException:
    return HTTPException(status, detail={"card": c})


def model_name() -> str:
    return (os.environ.get(factory.LOCAL_MODEL_ENV_VAR) or "").strip() or local.MODEL


def setup_problem() -> Optional[dict[str, Any]]:
    """Why no draft can start on this machine, as a card, or None.  Checked before every draft."""
    try:
        name = factory.provider_name()
    except ValueError as exc:
        return card("No drafting model is switched on", str(exc),
                    ["Open the .env file in the project folder.", "Add the line below (or 'bedrock' for Amazon Bedrock).",
                     "Restart this app."], command="CYTONN_LLM_PROVIDER=local", actions=[{"label": "Check again", "do": "recheck"}])
    if name == "local":
        if not (os.environ.get(local.EXA_KEY_ENV_VAR) or "").strip():
            return card("Web search is not set up", local.EXA_KEY_MISSING,
                        ["Add your Exa key to .env as below.", "Restart this app."], command="EXA_API_KEY=<your key>",
                        actions=[{"label": "Check again", "do": "recheck"}])
        url = (os.environ.get(local.OLLAMA_URL_ENV_VAR) or local.OLLAMA_URL).rstrip("/")
        try:
            got = httpx.get(f"{url}/api/tags", timeout=3).json()
        except (httpx.HTTPError, ValueError):
            return card("Ollama isn't answering", f"I knocked on {url} and nothing answered, so I have no model to write with.",
                        ["Open the Ollama app, or run the command below in a terminal.", "Then press Check again."],
                        command="ollama serve", actions=[{"label": "Check again", "do": "recheck"}])
        model = model_name()
        names = [m.get("name", "") for m in got.get("models", [])]
        if not any(n == model or n.split(":")[0] == model.split(":")[0] for n in names):
            return card(f"{model} isn't downloaded yet", "Ollama is running, but the model I draft with is not on this machine.",
                        ["Run the command below once (it is a few GB).", "Then press Check again."],
                        command=f"ollama pull {model}", actions=[{"label": "Check again", "do": "recheck"}])
        return None
    if name == "bedrock":
        problem = bedrock.env_problem()
        return problem and card("Amazon Bedrock isn't set up", problem,
                                ["Fill in the AWS settings in .env (see .env.example).", "Or switch to the local model with "
                                 "the line below.", "Restart this app."], command="CYTONN_LLM_PROVIDER=local",
                                actions=[{"label": "Check again", "do": "recheck"}])
    return card("Unknown drafting model", f"CYTONN_LLM_PROVIDER is set to {name!r}.", ["Set it to 'local' or 'bedrock'.",
                "Restart this app."], command="CYTONN_LLM_PROVIDER=local")


def bedrock_only(section: str) -> Optional[dict[str, Any]]:
    """Real Estate is read and written by the production model alone, so say so before a draft instead of failing in it."""
    if section != "real_estate" or _provider() != "local":
        return None
    return card("Real Estate needs the production model", "It is written from your snips and links, and only Claude on Amazon Bedrock can "
                "read those. This assistant is running on the local model, so nothing was drafted.",
                ["Your snips are kept, so carry on adding them.", "Draft it once the assistant is running on Bedrock."], tone="info",
                actions=[{"label": "Go to all sections", "do": "home"}])


def failure_card(exc: BaseException, section: str) -> dict[str, Any]:
    """A draft that stopped, in plain words, with what to do next."""
    retry = [{"label": "Try again", "do": f"draft:{section}"}, {"label": "Go to all sections", "do": "home"}]
    if isinstance(exc, local.SearchKeyError):
        return card("Web search refused the key", str(exc), ["Put a valid Exa key in .env.", "Restart this app, then try again."],
                    command="EXA_API_KEY=<your key>", actions=retry)
    text = f"{type(exc).__name__} {exc}"
    if isinstance(exc, httpx.ConnectError) and ("11434" in text or "ollama" in text.lower()):
        return card("I lost Ollama mid-draft", "The model stopped answering while I was writing.",
                    ["Check the Ollama app is still running.", "Try again: everything fetched so far is kept."],
                    command="ollama serve", actions=retry)
    if isinstance(exc, httpx.TimeoutException):
        return card("A source took too long", user_message(exc), ["Check your internet connection.", "Try again in a minute."],
                    actions=retry)
    return card("The draft stopped part-way", plain(user_message(exc)),
                ["Try again: a second run often gets past a site that was slow.",
                 "If it stops at the same place twice, copy this message for whoever maintains the tool."], actions=retry)


# --- weeks and readiness ----------------------------------------------------------------------------------------------

def week_of(text: str) -> Week:
    try:
        day = date.fromisoformat(text)
    except ValueError:
        raise refuse(422, card("That isn't a date I can read", f"{text!r} is not a date like 2026-12-11.",
                               ["Pick the week from the week menu."], tone="warn"))
    if day.weekday() != 4:
        raise refuse(422, card("A week ends on a Friday", f"{day_text(day)} is a {day.strftime('%A')}.",
                               ["Pick the Friday the week ends on."], tone="warn"))
    if day > assignment_friday():
        raise refuse(422, card("That week hasn't started yet", f"The week ending {day_text(day)} is still to come.",
                               ["Pick this week or an earlier one."], tone="warn"))
    return Week(day)


def section_of(slug: str) -> str:
    if slug not in SECTIONS:
        raise refuse(404, card("I don't draft that section", f"{slug!r} is not one of my five sections.",
                               ["Pick Fixed Income, Equities, Real Estate, Digital Payments or Focus of the Week."], tone="warn",
                               actions=[{"label": "Show sections", "do": "home"}]))
    return slug


# --- each section's conversations, kept so the analyst can scroll back through earlier weeks ----------------------------------

_HISTORY_LOCK = threading.Lock()


def _history_db() -> sqlite3.Connection:
    con = sqlite3.connect(DATA / "history.db")
    con.execute("CREATE TABLE IF NOT EXISTS history (cid TEXT PRIMARY KEY, section TEXT NOT NULL, week_label TEXT, "
                "started TEXT, updated TEXT, html TEXT NOT NULL)")
    con.execute("CREATE TABLE IF NOT EXISTS drafters (section TEXT NOT NULL, week TEXT NOT NULL, name TEXT NOT NULL, PRIMARY KEY (section, week))")
    return con



TOOLS = ("mmf", "tbill", "tbond")   # the pages that are not a weekly section; each keeps its own conversations too


def history_key(slug: str) -> str:
    return slug if slug in TOOLS else section_of(slug)


def focus_file(week: Week) -> Path:
    return DATA / "focus" / f"{week.ending.isoformat()}.json"


def focus_of(week: Week) -> dict[str, str]:
    try:
        return json.loads(focus_file(week).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


# A results-season Focus has a title per listed bank, more than the engine's 8. Raised here; each title is one more search and write-up.
focus_engine.MAX_SECTIONS = 20
_BULLET = re.compile(r"^\s*(?:[-*\u2022]|\d+[.)])\s+")


def topic_and_titles(text: str) -> tuple[str, str]:
    """The topic and the titles (one a line) from a typed or pasted list: split on new lines or semicolons; the first part
    is the topic, and "topic: first title" works too.  Bullets and list numbers are dropped."""
    parts = [p for p in (_BULLET.sub("", x).strip() for x in re.split(r"[;\n]", text)) if p]
    if not parts:
        return "", ""
    topic, _, first = parts[0].partition(":")
    return topic.strip(), "\n".join(t for t in [first.strip(), *parts[1:]] if t)


def period_of(week: Week) -> str:
    return normalize_period(WEEKLY, week.ending.isoformat())


def week_status(section: str, week: Week) -> dict[str, Any]:
    job = {"report_type": WEEKLY, "period": period_of(week), "section": section}
    ctx = ToolContext(job=job, db_path=DB, root=ROOT, snips_dir=SNIPS)
    return read_tools.week_status(read_tools.NoParams(), ctx)


def _shown(item: dict[str, Any]) -> str:
    if item["type"] == "table":
        rows = item.get("rows") or []
        return f"{len(rows)} row" + ("" if len(rows) == 1 else "s")
    return "" if item.get("value") in (None, "") else f"{item['value']}{item.get('unit') or ''}"


def _form_ask(item: dict[str, Any], why: str, required: bool) -> dict[str, Any]:
    keep = ("key", "label", "help", "source", "used_in", "unit", "min", "max", "mode", "example", "columns", "fixed_rows")
    if why in ("nothing typed and no workbook value", "not filled"):
        why = ""   # being asked already says so
    return {"kind": item["type"], "input": item.get("kind", ""), "required": required, "why": why,
            **{k: item[k] for k in keep if k in item}}


def _upload_ask(entry: dict[str, Any], required: bool) -> dict[str, Any]:
    slot = weekly_inputs.BY_SLUG[entry["key"]]
    return {"kind": "upload", "key": slot.slug, "label": slot.title, "why": entry["why"], "help": slot.help,
            "accept": f".{slot.kind}", "multiple": slot.per_day, "fetchable": slot.fetchable, "required": required}


NOTE_ASKS = {"fixed_income": [
    {"key": "bidding_range", "label": "Recommended T-bond bidding range", "noun": "a bidding range",
     "why": "The yields your team recommends bidding at, for each bond the Central Bank put on sale this week. It is the analysts' own "
            "call, usually guided by the NSE yield curve, and is printed exactly as typed. In a week with no bond on sale, skip it.",
     "example": "Our recommended bidding range for FXD1/2019/015 is 12.6%-12.8%"},
    {"key": "inflation_projection", "label": "Inflation projection for the month ahead", "noun": "an inflation projection",
     "why": "The analysts' own call, printed as typed. Only used in a week the report carries an inflation sentence.", "example": "to remain within 7.2% to 7.5%"}]}
_PERCENT = re.compile(r"\d\s*%")


def _found_file(week: Week, what: str) -> Path:
    return DATA / "lookups" / f"{week.ending.isoformat()}-{what}.json"


def _found(week: Week, what: str) -> Any:
    """What the look ahead found; None when it has not been looked for, or the look failed before it could tell."""
    try:
        return json.loads(_found_file(week, what).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def look_ahead(week: Week) -> None:
    """What decides whether Fixed Income's bidding range and pump prices are asked: the bonds the Central Bank put on sale, and
    whether EPRA's release can be read.  Each takes about half a minute, so they run on their own while the analyst answers the
    first cards.  EPRA's reading is kept, and the draft uses it."""
    def keep(what: str, value: Any) -> None:
        _found_file(week, what).parent.mkdir(parents=True, exist_ok=True)
        _found_file(week, what).write_text(json.dumps(value), encoding="utf-8")

    def pump_prices() -> None:
        try:
            epra_prices.fetch_prices(fixed_income.fuel_cycle(week)[0], weekly_inputs.WeeklyInputs(week, ROOT).results_dir)
            keep("pump-prices-failed", False)
        except Exception as exc:  # noqa: BLE001 - they are asked for instead, and the draft says why
            log.warning("pump prices not read: %s", type(exc).__name__)
            keep("pump-prices-failed", True)

    def bonds() -> None:
        try:
            keep("bonds", [b["issue"] for b in fixed_income.bonds_on_sale(tbond_prospectus.fetch_prospectuses(week.monday, week.ending))])
        except Exception as exc:  # noqa: BLE001 - the bidding range is then asked for without naming the bonds
            log.warning("bond prospectuses not read: %s", type(exc).__name__)

    for look in (bonds, *([pump_prices] if fixed_income.fuel_wanted(week) else [])):
        threading.Thread(target=look, daemon=True).start()


def asks_for(section: str, week: Week) -> dict[str, Any]:
    """What I still need from the analyst for this section and week, in the order I ask it: uploads, then values carried from
    last week to confirm, then what is typed, then the optional extras."""
    if section == "focus":   # no uploads or form: only the topic, then (optionally) the team's section titles
        topic = focus_of(week).get("topic")
        ask = [] if topic else [{"kind": "topic", "key": "topic", "required": True, "label": "This week's Focus topic",
                                 "why": "Type the topic. To give your own section titles, paste them after it as a list, one a line."}]
        return {"asks": ask, "optional": [], "fetched": [], "in_place": [f"Topic: {topic}"] if topic else []}
    status = week_status(section, week)
    groups = status["groups"]
    form = analyst.status(week, ROOT, section) if section in analyst.WORKBOOKS else None
    items = {i["key"]: i for g in (form or {}).get("groups", []) for i in g["items"]}
    required, optional = [], []
    for entry in groups["needs_analyst"]:
        if entry["kind"] == "upload":
            required.append(_upload_ask(entry, True))
        elif entry["key"] in items:
            required.append(_form_ask(items[entry["key"]], entry["why"], True))
    confirm = [{"key": e["key"], "label": e["label"], "why": e["why"], "value": _shown(items[e["key"]])}
               for e in groups["carried_or_suggested"] if e["key"] in items]
    for entry in groups["optional"]:
        if entry["key"].startswith("fuel_") and not _found(week, "pump-prices-failed"):
            continue   # read from EPRA by the tool: asked only when that failed
        if entry["kind"] == "upload":
            optional.append(_upload_ask(entry, False))
        elif entry["key"] in items:
            optional.append(_form_ask(items[entry["key"]], entry["why"], False))
    out = sorted(required, key=lambda a: a["kind"] != "upload")
    # The analysts' workbook holds most of what would otherwise be typed, so it is asked for first, even where the engine calls it optional.
    book = next((a for a in optional if a["kind"] == "upload" and a["key"].endswith("workbook")), None)
    if book:
        optional.remove(book)
        out.insert(0, {**book, "lead": True, "why": "Drop it and whatever it holds is filled in from it and not asked again. "
                       "Skip it and I'll ask for those figures one by one.",
                       "help": "A figure you type that differs from the workbook is flagged in the draft."})
    if confirm:
        out.insert(sum(a["kind"] == "upload" for a in out), {"kind": "confirm", "required": True, "items": confirm,
                                                            "label": "Values carried from last week"})
    if section == "real_estate":
        out.insert(0, {"kind": "snips", "required": False, "label": "Real Estate snips", "sectors": [{"id": sid, **row} for (sid, _), row in zip(snip_store.SECTORS, status.get("snips", []))],
                       "can_read": _provider() == "bedrock"})
    typed = {k for k, v in weekly_inputs.read_notes(week, ROOT).items() if _PERCENT.search(v)}   # one saved before the check is asked again
    notes = [{**n, "kind": "field", "input": "text", "required": False, "note": True} for n in NOTE_ASKS.get(section, []) if n["key"] not in typed]
    for n in notes:
        bonds = _found(week, "bonds") if n["key"] == "bidding_range" else []
        if bonds == []:
            optional.append(n)
            continue
        # a bond is on sale, or that is not known yet: the range has its own card, so it is not missed among the extras
        out.append({**n, "lead": True, **({"why": f"The Central Bank put {join_names(bonds)} on sale this week. What yields does your team "
                    "recommend bidding at? It is printed exactly as typed. Skip it if there is no recommendation."} if bonds else {})})
    return {"asks": out, "optional": optional, "fetched": [e["label"] for e in groups["fetched"]],
            "in_place": [e["label"] for e in groups["in_place"]]}


def _started(week: Week, section: str, mark: bool = False) -> bool:
    """Whether this section was started for this week, so coming back to it carries on instead of starting over."""
    path, key = DATA / "started.json", f"{week.ending.isoformat()}:{section}"
    try:
        seen = set(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        seen = set()
    if mark and key not in seen:
        path.write_text(json.dumps(sorted(seen | {key})), encoding="utf-8")
    return mark or key in seen


def _decided_by(run_id: int, name: str = "") -> str:
    """Who approved or rejected a draft; given a name, records it. Empty without sign-in."""
    path = DATA / "approvals.json"
    try:
        seen = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        seen = {}
    if name:
        seen[str(run_id)] = name
        path.write_text(json.dumps(seen), encoding="utf-8")
    return seen.get(str(run_id), "")


def _provider() -> str:
    try:
        return factory.provider_name()
    except ValueError:
        return ""


# --- drafts -----------------------------------------------------------------------------------------------------------

@dataclass
class Draft:
    id: str
    section: str
    week: Week
    log: EventLog = field(default_factory=EventLog)
    state: str = "drafting"
    result: Optional[dict[str, Any]] = None
    error: Optional[dict[str, Any]] = None
    by: str = ""   # who asked for it
    started: float = field(default_factory=time.time)
    abandoned: bool = False   # its seat was taken over while it hung: whatever it finishes is thrown away


DRAFTS: dict[str, Draft] = {}
# The main tool's own seats: CYTONN_DRAFT_CONCURRENCY drafts at once (default 3), then a queue of CYTONN_DRAFT_QUEUE_MAX (default 20).
BUSY = threading.BoundedSemaphore(draft_concurrency())
QUEUE: deque[Draft] = deque()
QLOCK = threading.Lock()


STALE_AFTER = 60 * 60   # as the main tool: a draft this old is stuck


def take_over_stale() -> bool:
    """Every seat is taken: if one has been held past the stale limit, give it up and let the new draft use it.  Python
    cannot kill the stuck thread, so it is marked and its result is dropped if it ever finishes."""
    stuck = [d for d in DRAFTS.values() if d.state == "drafting" and not d.abandoned and time.time() - d.started > STALE_AFTER]
    if not stuck:
        return False
    old = min(stuck, key=lambda d: d.started)
    old.abandoned, old.state = True, "failed"
    old.error = card("That draft got stuck", "It ran for over an hour without finishing, so I gave its place to another draft.",
                     ["Ask me to draft it again."], tone="warn")
    return True


def begin(d: Draft) -> None:
    d.state = "drafting"
    threading.Thread(target=work, args=(d,), daemon=True).start()


def start_next() -> None:
    """A seat came free: the longest waiting draft takes it."""
    with QLOCK:
        while QUEUE and BUSY.acquire(blocking=False):
            begin(QUEUE.popleft())


def _downloads_db() -> sqlite3.Connection:
    con = _history_db()
    con.execute("CREATE TABLE IF NOT EXISTS downloads (id TEXT PRIMARY KEY, at TEXT, section TEXT NOT NULL, week TEXT NOT NULL, name TEXT NOT NULL)")
    if "drafted_by" not in [c[1] for c in con.execute("PRAGMA table_info(downloads)")]:
        con.execute("ALTER TABLE downloads ADD COLUMN drafted_by TEXT NOT NULL DEFAULT ''")
    return con


def keep_download(section: str, week: Week, path: Path) -> None:
    """A copy of each Word file handed out, so the Downloads page gives back exactly that version after a redraft."""
    key = uuid.uuid4().hex
    (DATA / "downloads").mkdir(parents=True, exist_ok=True)
    shutil.copyfile(path, DATA / "downloads" / f"{key}.docx")
    with _HISTORY_LOCK, _downloads_db() as con:
        rows = con.execute("SELECT DISTINCT name FROM drafters WHERE week = ? AND (section = ? OR ? = 'all') ORDER BY name",
                           (week.ending.isoformat(), section, section)).fetchall()
        con.execute("INSERT INTO downloads (id, at, section, week, name, drafted_by) VALUES (?, datetime('now'), ?, ?, ?, ?)",
                    (key, section, week.ending.isoformat(), path.name, ", ".join(r[0] for r in rows)))


def to_check(review: Any, blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """What nothing independent confirms, gathered under the part it belongs to, so a 34-row table is one line and not 34."""
    titles = sorted((b.get("title") or "" for b in blocks), key=len, reverse=True)
    parts: dict[str, list[str]] = {}
    for ref in (i.ref for i in review.review_items if i.status == NOT_AUTO_VERIFIED):
        title = next((t for t in titles if t and ref.startswith(t + ": ")), ref.partition(": ")[0])
        parts.setdefault(title, []).append(ref[len(title) + 2:])
    return [{"part": t, "count": len(rows), "rows": [r for r in rows if r] if len(rows) <= 5 else []} for t, rows in parts.items()]


def summarize(review: Any) -> dict[str, Any]:
    blocks = review.section.get("blocks", [])
    return {"run_id": review.run_id, "decision": review.decision, "counts": review_counts(review), "dev": is_dev_mode_review(review),
            "groups": triage.groups(review), "to_check": to_check(review, blocks),
            "by": _decided_by(review.run_id) if review.decision else ""}


def work(d: Draft) -> None:
    try:
        spec = report_sections.spec_for(WEEKLY, d.section)
        current_observer.set(d.log)
        if _provider() == "bedrock":
            gather_sources(d.week, d.section, d.log)
        if d.section == "fixed_income":
            fetch_cbk_tables(d.week, d.log)
            fill_chart_history(d.week, d.log)
        saved = focus_of(d.week) if d.section == "focus" else {}
        ctx = DraftContext(report_type=WEEKLY, period=period_of(d.week), db_path=DB, week_ending=d.week.ending,
                           inputs_root=ROOT, on_event=d.log, topic=saved.get("topic"),
                           sections=tuple(clean_sections(saved["sections"])) if saved.get("sections") else ())
        files = list(sent_files(d.section, d.week, ROOT, SNIPS))   # before the build: a file that lands while it drafts is late
        review = spec.build(ctx)
        if d.abandoned:
            return   # its seat went to another draft while it hung
        review.section["drafted_from"] = {"files": files, "automatic": d.by == auto.AUTOMATIC}
        review.report_type, review.period = WEEKLY, ctx.period   # a weekly build knows nothing of report types (api/deps.py stamp)
        review_store.save_review(review, section=d.section, db_path=DB)
        chart_store.persist(review)
        edited.keep_final(DATA, d.section, d.week.ending.isoformat(), "redrafted", d.by)
        with _HISTORY_LOCK, _history_db() as con:
            con.execute("INSERT OR REPLACE INTO drafters VALUES (?, ?, ?)", (d.section, d.week.ending.isoformat(), d.by))
        d.result, d.state = summarize(review), "done"
    except Exception as exc:  # noqa: BLE001 - every failure becomes a card on the screen
        log.warning("draft of %s failed: %s: %s", d.section, type(exc).__name__, exc)
        if not d.abandoned:
            d.error, d.state = failure_card(exc, d.section), "failed"
    finally:
        if not d.abandoned:
            BUSY.release()
            start_next()


def latest_review(section: str, week: str) -> Any:
    return review_store.load_latest_review(section, report_type=WEEKLY, period=normalize_period(WEEKLY, week), db_path=DB)


def keep_edited(section: str, week: str, how: str, who: str, name: str, data: bytes, draft: bytes, at: Any = None) -> Optional[dict[str, int]]:
    """Someone's edited file becomes the section's final: the counts of what it changed, or None when it changes nothing or is
    already kept.  An unchanged file is only the draft going round, so it never settles anything."""
    found = edited.changes(edited.lines(draft), edited.lines(data))
    name = re.sub(r'[\x00-\x1f<>:"/\\|?*]', "_", name)[-150:] or "edited.docx"
    if not found or not edited.keep_final(DATA, section, week, how, who, name, data, draft, found, at):
        return None
    return edited.counts(found)


def word_from_mail(data: bytes, filename: str, sender: str, sent: Any) -> Optional[dict[str, Any]]:
    """A Word file the team emailed each other: kept as its section's final when it is an edited draft of ours.  This is not an
    approval, only the newest version the team sent; the section says whose it is and when it came."""
    try:
        got = edited.recognise(DATA, data, (date.today() - timedelta(weeks=5)).isoformat())
    except edited.NotWord:
        return None
    if got is None:
        return None
    section, week, draft = got
    name, address = parseaddr(sender)
    known = {u["email"].lower(): u["name"] for u in auto_store.list_users_for_notification(accounts.users_db())} if accounts.sign_in_on() else {}
    who = known.get(address.lower()) or name or address
    n = keep_edited(section, week, "emailed", who, filename, data, draft, sent)
    if n is None:
        return None
    activity.record(DATA / "history.db", who, "Emailed an edited version", section, week, filename)
    return {"slot": "final", "section": section, "title": SECTIONS[section]["title"], "stored_name": filename, "read_date": week}


def reads_inbox() -> bool:
    """Whether edited Word files are picked up from the mailbox: it is set up, with the list of who may send to it."""
    return inbox_ingest.ingest_configured() and bool((os.environ.get(inbox_ingest.ALLOWED_SENDERS_ENV) or "").strip())


_LOOKED: dict[str, float] = {}   # when each week's mailbox was last read because a page was opened


def place_notes(week: Week, notes: dict[str, Any]) -> bool:
    """Put the analysts' typed text straight into the open Fixed Income draft: nothing is fetched and no model runs.
    False when there is no draft it can go into (none yet, one running, already decided, or no part for it): a draft reads it."""
    typed = {n["key"]: text for n in NOTE_ASKS["fixed_income"] if (text := weekly_inputs.read_notes(week, ROOT).get(n["key"])) and n["key"] in notes}
    review = review_store.load_latest_review("fixed_income", report_type=WEEKLY, period=period_of(week), db_path=DB)
    running = any(d.section == "fixed_income" and d.week.ending == week.ending and d.state in ("drafting", "queued") for d in DRAFTS.values())
    if not typed or review is None or review.decision or running:
        return False
    try:
        for key, text in typed.items():
            review = sentence_edit.put_typed_text(review, key, text).review
    except sentence_edit.SentenceError:
        return False
    review_store.save_review(review, section="fixed_income", db_path=DB)
    chart_store.persist(review)
    return True


def pieces(week: Week, section: str) -> list[Any]:
    saved = focus_of(week)
    titles = clean_sections(saved["sections"]) if section == "focus" and saved.get("sections") else []
    if section == "real_estate":
        return []   # written from the snips, nothing is searched
    return pieces_for(WEEKLY, period_of(week), section, sections=titles, today=week.ending) or []


def gather_sources(week: Week, section: str, on_event: Any = None) -> None:
    """What the main tool's draft run does first on Bedrock, which only reads saved sources: look for each piece's pages.
    Never raises, so a draft goes ahead with whatever is saved."""
    try:
        source_gather.gather(pieces(week, section), on_event=on_event, limits=source_gather.limits_from_env(section))
    except Exception as exc:  # noqa: BLE001
        log.warning("gathering sources for %s was skipped: %s", section, type(exc).__name__)


def fetch_cbk_tables(week: Week, on_event: Any = None) -> list[dict[str, Any]]:
    """The CBK form tables of Fixed Income, as the main tool fetches them when a draft starts.  A table someone typed or
    confirmed is never replaced; one that cannot be fetched is left for the analyst and said so."""
    form = analyst.read_form(week, ROOT)
    done = []
    for key in fetched_items.FETCHERS:
        label = analyst.TABLES[key].label
        if key in form["tables"] and key not in form["unconfirmed"] and form["carried"].get(key, {}).get("from") != analyst.FETCHED:
            continue
        emit(on_event, SOURCE_STARTED, label)
        try:
            rows, note = fetched_items.fetch(key, week)
            analyst.fetched(week, key, rows, note, ROOT, DB)
            history_weekly.record_fetch(week, key, rows, note, DB)
            done.append({"label": label, "ok": True})
            emit(on_event, SOURCE_FINISHED, label)
        except Exception as exc:  # noqa: BLE001 - one table failing leaves the others
            done.append({"label": label, "ok": False, "detail": user_message(exc)})
            emit(on_event, SOURCE_FAILED, label, detail=f"not fetched: {user_message(exc)}")
    return done


def files_in_use(week: Week, section: str) -> list[str]:
    """The names of the week's files a draft reads, so a redraft that asks for nothing still says what it is made from."""
    return [entry["original_name"] + (" (from the mailbox)" if entry.get("from_mailbox") else "")
            for entry in weekly_inputs.read_manifest(week, ROOT).values()
            if entry.get("matches") and section in getattr(weekly_inputs.BY_SLUG.get(entry.get("slot")), "sections", ())]


def fill_chart_history(week: Week, on_event: Any = None) -> None:
    """The earlier weeks behind the Fixed Income charts.  A new copy of this app starts with none, and one week's draft adds one
    week.  CBK's own files come first and the analysts' workbook fills the days they don't give; a point already kept is never
    replaced.  Anything that can't be read is said in the steps and the draft goes on without it."""
    def step(label: str, read: Any) -> None:
        emit(on_event, SOURCE_STARTED, label)
        try:
            read()
            emit(on_event, SOURCE_FINISHED, label)
        except Exception as exc:  # noqa: BLE001 - a chart without its history is marked missing in the draft
            log.warning("chart history not read (%s): %s", label, type(exc).__name__)
            emit(on_event, SOURCE_FAILED, label, detail=f"not read: {user_message(exc)}")

    for spec, source, label in ((store_series.TBILL_SUBSCRIPTION, tbills, "CBK's T-bill results"),
                                (store_series.IMPORT_COVER, reserves, "CBK's weekly bulletins")):
        start = store_series.window_start(spec, week.ending)
        weeks = (week.ending - start).days // 7
        if all(len(line.points) >= weeks * 0.9 for line in store_series.read_store_series(DB, spec, week.ending).lines):
            continue
        cache = ResultsCache(DATA / "chart_history", probe=None)   # old files don't change, so a kept one isn't checked again
        step(f"{label} since {start:%B %Y}, for the charts (several minutes, first time only)",
             lambda: source.backfill(DB, start, week.ending + timedelta(days=7), get=cache.get, apply=True))

    book = weekly_inputs.week_dir(week, ROOT) / "fi_workbook.xlsx"
    if book.is_file():
        def from_workbook() -> None:
            plan = importer.read_workbook(Workbook(book.read_bytes(), book.name))
            plan.points = [p for p in plan.points if p["key"] == "fi.interbank.rate" or p["key"].startswith("fi.reserves.")]
            importer.apply(DB, plan)
        step("Fixed income workbook, earlier interbank rates and reserves", from_workbook)


# --- the app ----------------------------------------------------------------------------------------------------------

def create_app(load_dotenv: bool = True) -> FastAPI:
    if load_dotenv:
        env.load_env(quiet=True)
    DATA.mkdir(parents=True, exist_ok=True)
    sections.init_db(DB)
    app = FastAPI(title="Cytonn Weekly Assistant")

    @app.exception_handler(Exception)
    async def unexpected(request: Request, exc: Exception) -> JSONResponse:
        log.exception("unexpected error on %s", request.url.path)
        return JSONResponse({"detail": {"card": card("Something went wrong on my side", user_message(exc),
                                                     ["Try that again.", "If it keeps happening, let Clive know."],
                                                     actions=[{"label": "Start over", "do": "home"}])}}, status_code=500)

    @app.get("/api/hello")
    def hello() -> dict[str, Any]:
        friday = assignment_friday()   # the week assignments and their emails are about
        weeks = [friday - timedelta(weeks=n) for n in range(8)]
        name = _provider()
        return {"provider": name, "model": model_name() if name == "local" else ("Claude on Bedrock" if name == "bedrock" else ""),
                "dev": name == "local", "problem": setup_problem(), "inbox": reads_inbox(),
                "weeks": [{"value": w.isoformat(), "label": day_text(w)} for w in weeks]}

    @app.get("/api/plan/{week_ending}")
    def plan(week_ending: str, request: Request) -> dict[str, Any]:
        """Each section's readiness for the week: what I fetch, what I need, and where its last draft stands."""
        week = week_of(week_ending)
        runs = report_sections.latest_runs(DB, WEEKLY, period_of(week))
        out = []
        for slug, meta in SECTIONS.items():
            got = asks_for(slug, week)
            needs = [a["label"] for a in got["asks"] if a["required"] and not a.get("fetchable")]
            run = runs.get(slug)
            hint = ""
            if slug == "real_estate":
                snips = next((a for a in got["asks"] if a["kind"] == "snips"), {"sectors": []})
                if not any(s["confirmed"] for s in snips["sectors"]):
                    hint = "The local model can't draft it; you can still send me snips to keep" if bedrock_only(slug) else "REITs ready now; send snips or article links for the sector news"
            out.append({"slug": slug, **meta, "needs": needs, "optional": [a["label"] for a in got["optional"]],
                        "hint": hint, "blocked": bool(bedrock_only(slug)), "drafted": bool(run), "run_id": run and run["run_id"],
                        "file": file_state(slug, week.ending.isoformat(), run) if run else ""})
        if week.ending == assignment_friday():   # assignments are only about this week
            held = accounts.assignees(request)
            for s in out:
                s.update(held.get(s["slug"], {}))
                s["auto"] = accounts.automatic_note(s["slug"], week.ending, request)
        order = sorted(out, key=lambda s: (s["blocked"], s["drafted"], len(s["needs"])))
        return {"week_ending": week.ending.isoformat(), "week_label": day_text(week.ending), "sections": out,
                "suggested": order[0]["slug"]}

    @app.post("/api/prepare/{week_ending}/{section}")
    def prepare(week_ending: str, section: str) -> dict[str, Any]:
        """The work I do before asking anything: carry last week's form forward and fetch what the engine can fetch."""
        week, section = week_of(week_ending), section_of(section)
        mark_opened(ROOT, week, section, datetime.now(timezone.utc))   # the Saturday reminders stop once its files are in too
        done: list[dict[str, Any]] = []
        problems: list[dict[str, Any]] = []
        if section in analyst.WORKBOOKS:
            try:
                analyst.carry_forward(week, ROOT, DB)
                done.append({"label": "Last week's figures carried forward, waiting for you to confirm", "ok": True})
            except weekly_inputs.InputError:
                pass   # nothing to carry (the first week on this machine, or already carried): nothing to say
        _started(week, section, mark=True)
        if inbox_ingest.ingest_configured():
            try:
                got = inbox_ingest.ingest_week(week, inputs_root=ROOT, db_path=DB, snips_root=SNIPS, people_db=accounts.users_db(),
                                               on_word=word_from_mail)
                n = len(got.get("stored", []))
                done.append({"label": f"Mailbox checked: {n} file{'s' if n != 1 else ''} filed for this week" if n else "Mailbox checked: nothing new for this week", "ok": True})
            except Exception as exc:  # noqa: BLE001 - a mailbox that can't be read must not stop the section
                log.warning("mailbox check failed: %s", type(exc).__name__)
                problems.append(card("I couldn't read the mailbox", "The mailbox didn't answer, so I could not look for this week's files.",
                                     ["Upload the files yourself, or start again in a minute."], tone="warn"))
        bulletin = weekly_inputs.BY_SLUG[weekly_inputs.CBK_BULLETIN]
        if section in bulletin.sections and not _received(week, bulletin.slug):
            try:
                data, url = fetch_week_bulletin(cbk_bulletin.fetch_bulletin, week)
                weekly_inputs.store(week, bulletin.slug, data, url.rsplit("/", 1)[-1], ROOT, fetched_from=url, db_path=DB)
                done.append({"label": "CBK Weekly Bulletin fetched from centralbank.go.ke", "ok": True})
            except LookupError:
                problems.append(card("CBK hasn't published this week's bulletin yet",
                                     f"I looked on centralbank.go.ke for the bulletin of {' or '.join(day_text(d) for d in week.report_dates)} and it isn't there.",
                                     ["CBK usually posts it on Friday afternoon: try again later.",
                                      "Or upload the PDF if you already have it."], tone="warn",
                                     actions=[{"label": "Upload it", "do": f"upload:{bulletin.slug}"},
                                              {"label": "Try again", "do": "prepare"}]))
            except weekly_inputs.InputError as exc:
                problems.append(card("CBK's file didn't read as the Weekly Bulletin", str(exc),
                                     ["Upload the bulletin yourself."], tone="warn",
                                     actions=[{"label": "Upload it", "do": f"upload:{bulletin.slug}"}]))
            except Exception as exc:  # noqa: BLE001 - shown to the analyst
                problems.append(card("I couldn't reach CBK", user_message(exc),
                                     ["Check your internet connection and try again.", "Or upload the bulletin yourself."],
                                     tone="warn", actions=[{"label": "Try again", "do": "prepare"},
                                                           {"label": "Upload it", "do": f"upload:{bulletin.slug}"}]))
        if section == "fixed_income":
            look_ahead(week)
            for got in fetch_cbk_tables(week):
                if got["ok"]:
                    done.append({"label": f"{got['label']} fetched from CBK", "ok": True})
                else:
                    problems.append(card(f"{got['label']}: not fetched", got["detail"],
                                         ["I'll ask you to type it instead, or the draft marks it missing."], tone="warn"))
        return {"done": done, "problems": problems, **asks_for(section, week)}

    @app.post("/api/focus/{week_ending}")
    async def focus(week_ending: str, request: Request) -> dict[str, Any]:
        week = week_of(week_ending)
        topic, titles = topic_and_titles(str((await request.json()).get("text", "")))
        try:
            saved = {"topic": clean_topic(topic), "sections": titles}
            if titles:
                clean_sections(titles)
        except ValueError as exc:
            raise refuse(422, card("I can't use that topic", str(exc).capitalize() + ".", ["Type the topic again."], tone="warn"))
        focus_file(week).parent.mkdir(parents=True, exist_ok=True)
        focus_file(week).write_text(json.dumps(saved), encoding="utf-8")
        return asks_for("focus", week)

    def link_parts(week: Week, section: str) -> list[Any]:
        """Where a pasted link can go. Real Estate searches nothing, so its parts are the sectors a snip can go to."""
        if section == "real_estate":
            return [SimpleNamespace(subject=label, end=week.ending) for label in snip_store.LIVE.values()]
        return pieces(week, section)

    @app.get("/api/sources/{week_ending}/{section}")
    def list_sources(week_ending: str, section: str) -> dict[str, Any]:
        week = week_of(week_ending)
        return {"reads": _provider() == "bedrock",
                "pieces": [{"subject": p.subject, "sources": len(source_store.list_for(p.subject, p.end))} for p in link_parts(week, section_of(section))]}

    @app.post("/api/sources/{week_ending}/{section}")
    async def add_source(week_ending: str, section: str, request: Request) -> dict[str, Any]:
        week, body = week_of(week_ending), await request.json()
        piece = next((p for p in link_parts(week, section_of(section)) if p.subject == body.get("subject")), None)
        if piece is None:
            raise refuse(422, card("I don't know which part that link is for", "Pick one of the parts I listed.", ["Type its number."], tone="warn"))
        try:
            added = await run_in_threadpool(source_store.fetch_page, str(body.get("url", "")), piece.subject, piece.end)
        except source_store.SourceError as exc:
            raise refuse(422, card("I couldn't take that link", str(exc), ["Check the address and paste it again."], tone="warn"))
        return {"host": added.meta().get("host", ""), "subject": piece.subject, "reads": _provider() == "bedrock"}

    @app.get("/api/asks/{week_ending}/{section}")
    def asks(week_ending: str, section: str) -> dict[str, Any]:
        return asks_for(section_of(section), week_of(week_ending))

    @app.post("/api/upload/{week_ending}/{slot}")
    async def upload(week_ending: str, slot: str, request: Request, filename: str = "") -> dict[str, Any]:
        week = week_of(week_ending)
        data = await request.body()
        name = filename or "the file"
        if len(data) > MAX_UPLOAD:
            raise refuse(413, card(f"{name} is too big", f"It is {len(data) / 1048576:.1f} MB; I take up to 30 MB.",
                                   ["Check it is the right file.", "Save it smaller and send it again."], tone="warn"))
        try:
            entry = weekly_inputs.store(week, slot, data, filename, ROOT, db_path=DB)
        except weekly_inputs.InputError as exc:
            raise refuse(422, card(f"I couldn't use {name}", str(exc),
                                   ["Check it is this week's file, as the team saves it.", "Send the right one with the + button."],
                                   tone="warn"))
        note = "" if entry["matches"] else (entry.get("note") or "It looks like it is for another week.")
        return {"ok": True, "stored": entry["stored_name"], "note": note}

    @app.get("/api/charts/{week_ending}/{section}")
    def charts(week_ending: str, section: str) -> dict[str, Any]:
        """The section's charts: drawn by the tool, uploaded by the team, or still needed for the Word file."""
        week, section = week_of(week_ending), section_of(section)
        review = review_store.load_latest_review(section, report_type=WEEKLY, period=period_of(week), db_path=DB)
        blocks = review.section.get("blocks", []) if review else []
        drawn = {b["caption"] for b in blocks if b.get("kind") == "chart" and b.get("status") == "drawn"}
        out = []
        for s in chart_uploads.slots():
            if s["section"] == section:
                state = "uploaded" if chart_uploads.image(week, s["key"], ROOT) else "drawn" if s["caption"] in drawn else "needed"
                out.append({"key": s["key"], "title": s["title"], "state": state})
        return {"charts": out}

    @app.put("/api/charts/{week_ending}/{key}")
    async def put_chart(week_ending: str, key: str, request: Request) -> dict[str, Any]:
        week = week_of(week_ending)
        if key not in chart_uploads.KEYS:
            raise refuse(404, card("I don't know that chart", f"{key!r} is not one of the report's charts.", ["Draft the section again."], tone="warn"))
        data = await request.body()
        try:
            chart_uploads.store(week, key, data, ROOT)
        except weekly_inputs.InputError as exc:
            raise refuse(422, card("I couldn't use that image", str(exc), ["Save the chart as a PNG or JPEG under 5 MB and send it again."], tone="warn"))
        return {"ok": True}

    @app.post("/api/form/{week_ending}")
    async def form(week_ending: str, request: Request) -> dict[str, Any]:
        week = week_of(week_ending)
        body = await request.json()
        changes = {k: body.get(k) for k in ("fields", "tables", "confirm") if body.get(k)}
        left_out = ""
        for typed in (body.get("notes") or {}, changes.get("fields") or {}):
            for key, text in typed.items():
                if isinstance(text, str):
                    typed[key], found = without_command(text)
                    left_out = found or left_out
        for n in NOTE_ASKS["fixed_income"]:   # printed as typed, so a slip such as "560000" would reach the report
            typed = str((body.get("notes") or {}).get(n["key"]) or "").strip()
            if typed and not _PERCENT.search(typed):
                raise refuse(422, card(f"That doesn't read as {n['noun']}", f"I got “{typed[:80]}”, which has no percentage in it.",
                                       [f"Type it as it should print, for example “{n['example']}”."], tone="warn"))
        try:
            if body.get("notes"):
                weekly_inputs.write_notes(week, body["notes"], ROOT)
            if changes:
                analyst.save_form(week, changes, ROOT, DB)
        except weekly_inputs.InputError as exc:
            lines = str(exc).splitlines()
            raise refuse(422, card("That value didn't pass my checks", lines[0], lines[1:] + ["Correct it and send it again."],
                                   tone="warn"))
        return {"ok": True, "placed": place_notes(week, body.get("notes") or {}), "left_out": left_out}

    @app.post("/api/snip/{week_ending}/{sector}")
    async def snip(week_ending: str, sector: str, request: Request, filename: str = "") -> dict[str, Any]:
        week = week_of(week_ending)
        data = await request.body()
        try:
            entry = snip_store.add(week.ending, sector, filename, data, SNIPS)
        except snip_store.SnipError as exc:
            raise refuse(422, card(f"I couldn't keep {filename or 'that snip'}", str(exc), ["Send another file."], tone="warn"))
        if _provider() != "bedrock":
            return {"hash": entry["hash"], "text": None,
                    "note": "Kept. Reading a snip needs the production model (Bedrock); with the local model this sector "
                            "stays out of the draft."}
        provider = factory.get_narrative_provider()
        try:
            if entry.get("kind") == "pdf":
                pages, ocr_pages = snip_store.pdf_pages(week.ending, entry["hash"], SNIPS)
                found = [p for chunk in snip_store.pdf_chunks(pages)
                         for p in provider.read_pdf_passages(snip_store.LABELS[sector], chunk)]
                passages, dropped = snip_store.check_passages(found, pages)
                snip_store.pdf_reading(week.ending, entry["hash"], {"passages": passages, "dropped": dropped,
                                                                   "ocr_pages": ocr_pages}, SNIPS)
                text = "\n\n".join(f"Page {p['page']}: {p['quote']}" for p in passages)
            else:
                image, media = snip_store.image_bytes(week.ending, entry["hash"], SNIPS)
                text = provider.read_snip(image, media)
                snip_store.reading(week.ending, entry["hash"], text, SNIPS)
        except Exception as exc:  # noqa: BLE001 - kept, unread: the analyst can retry or move on
            raise refuse(502, card("I kept the snip but couldn't read it", user_message(exc),
                                   ["Send it again in a minute.", "Or carry on: an unread snip stays out of the draft."],
                                   tone="warn"))
        return {"hash": entry["hash"], "text": text[:4000], "note": ""}

    @app.post("/api/snip/{week_ending}/{h}/confirm")
    def confirm_snip(week_ending: str, h: str) -> dict[str, Any]:
        week = week_of(week_ending)
        try:
            snip_store.confirm(week.ending, h, SNIPS)
        except snip_store.SnipError as exc:
            raise refuse(422, card("I couldn't confirm that snip", str(exc), ["Upload it again."], tone="warn"))
        return {"ok": True}

    @app.post("/api/draft/{week_ending}/{section}")
    def draft(week_ending: str, section: str, request: Request) -> dict[str, Any]:
        week, section = week_of(week_ending), section_of(section)
        problem = setup_problem() or bedrock_only(section)
        if problem:
            raise refuse(409, problem)
        same = next((d for d in DRAFTS.values() if d.state in ("drafting", "queued") and d.section == section and d.week.ending == week.ending), None)
        if same:
            return {"id": same.id, "already": True}   # a second click on the same draft: follow the one running or waiting
        d = Draft(id=uuid.uuid4().hex, section=section, week=week, by=accounts.user_name(request))
        files = files_in_use(week, section)
        with QLOCK:
            if BUSY.acquire(blocking=False):
                DRAFTS[d.id] = d
                begin(d)
                return {"id": d.id, "files": files}
            if take_over_stale():
                DRAFTS[d.id] = d
                begin(d)
                return {"id": d.id, "files": files}
            if len(QUEUE) >= draft_queue_max():
                raise refuse(429, card("The drafting queue is full", f"{len(QUEUE)} drafts are already waiting for a seat.",
                                       ["Try again in a few minutes."], tone="info", actions=[{"label": "Try again", "do": f"draft:{section}"}]))
            d.state = "queued"
            DRAFTS[d.id] = d
            QUEUE.append(d)
            return {"id": d.id, "queued": True, "position": len(QUEUE), "files": files}

    @app.post("/api/history/{section}/{cid}")
    async def save_history(section: str, cid: str, request: Request) -> dict[str, Any]:
        history_key(section)
        body = await request.json()
        html = str(body.get("html", ""))
        if not re.fullmatch(r"[a-z0-9]{8,40}", cid) or len(html) > MAX_HISTORY:
            raise refuse(422, card("I couldn't keep this conversation", "It is too long to save as one piece, so it won't "
                                   "show in this section's history.", ["Start a new chat for the next piece of work."], tone="info"))
        with _HISTORY_LOCK, _history_db() as con:
            con.execute("INSERT INTO history (cid, section, week_label, started, updated, html) VALUES (?, ?, ?, ?, datetime('now'), ?) "
                        "ON CONFLICT(cid) DO UPDATE SET html = excluded.html, updated = excluded.updated",
                        (cid, section, str(body.get("week_label", ""))[:60], str(body.get("started", ""))[:40], html))
        return {"ok": True}

    @app.get("/api/history/{section}")
    def read_history(section: str, exclude: str = "") -> dict[str, Any]:
        history_key(section)
        with _HISTORY_LOCK, _history_db() as con:
            rows = con.execute("SELECT cid, week_label, started, html FROM history WHERE section = ? AND cid != ? ORDER BY started, updated",
                               (section, exclude)).fetchall()
        return {"conversations": [{"cid": c, "week_label": w, "started": st, "html": h} for c, w, st, h in rows]}

    @app.get("/api/active")
    def active() -> dict[str, Any]:
        """The draft running now, so a reloaded page can follow it again."""
        d = next((d for d in DRAFTS.values() if d.state in ("drafting", "queued")), None)
        return {"id": d.id, "section": d.section, "week": d.week.ending.isoformat()} if d else {}

    @app.get("/api/last/{week_ending}/{section}")
    def last_draft(week_ending: str, section: str) -> dict[str, Any]:
        """What an analyst coming back to a section should see: the draft still running, why the last one stopped, or the
        saved draft."""
        week, section = week_of(week_ending), section_of(section)
        d = next((d for d in reversed(list(DRAFTS.values())) if d.section == section and d.week.ending == week.ending), None)
        if d and d.state in ("drafting", "queued"):
            return {"id": d.id}
        if d and d.state == "failed":
            return {"error": d.error}
        review = review_store.load_latest_review(section, report_type=WEEKLY, period=period_of(week), db_path=DB)
        if review is None:
            return {"started": _started(week, section)}
        return {"result": {**summarize(review), **edited.state(DATA, section, week.ending.isoformat()), "automatic": bool((review.section.get("drafted_from") or {}).get("automatic")),
                           "late": late_files(review, section, week, ROOT, SNIPS),
                           "without": [] if review.decision else missing_sources(section, week, ROOT, SNIPS, analyst_only=True)}}

    @app.get("/api/draft/{draft_id}")
    def draft_state(draft_id: str, after: int = 0) -> dict[str, Any]:
        d = DRAFTS.get(draft_id)
        if d is None:
            raise refuse(404, card("I lost track of that draft", "This app was restarted while it was running, and I only "
                                   "follow drafts in memory.", ["Ask me to draft the section again."],
                                   actions=[{"label": "Start over", "do": "home"}]))
        events = [{**e.to_dict(), "label": plain(e.label), "detail": plain(e.detail or "")} for e in d.log.events if e.seq > after]
        ahead = list(QUEUE).index(d) if d in QUEUE else 0
        return {"state": d.state, "ahead": ahead, "events": events, "result": d.result, "error": d.error}

    @app.get("/api/download/{week_ending}/{section}")
    def download(week_ending: str, section: str, request: Request, draft: bool = False) -> FileResponse:
        """The section's final when someone edited it, else the tool's draft; ``draft`` gives the draft that final was made from.
        The whole report ("all") is always the tool's own text."""
        week, section = week_of(week_ending), None if section == "all" else section_of(section)
        final = section and edited.state(DATA, section, week.ending.isoformat())["final"]
        if final:
            name = f"Draft before {final['name']}" if draft else final["name"]
            return FileResponse(edited.final_file(DATA, final, "draft" if draft else "final"), filename=name, media_type=DOCX)
        try:
            path = weekly_export.write_weekly_report(DB, period_of(week), EXPORTS, section=section, inputs_root=ROOT)
        except weekly_export.ExportNotAllowed as exc:
            raise refuse(409, card("There's nothing to download yet", str(exc), ["Draft the section first."], tone="warn",
                                   actions=[{"label": "Draft it", "do": f"draft:{section}"}]))
        if section:
            edited.hand_out(DATA, section, week.ending.isoformat(), path, email=accounts.user_email(request))
        keep_download(section or "all", week, path)
        apart = "" if section else ", ".join(s for s in SECTIONS if edited.state(DATA, s, week.ending.isoformat())["final"])
        review = section and latest_review(section, week.ending.isoformat())
        return FileResponse(path, filename=path.name, media_type=DOCX,   # what the page says after it: see checkDownload in app.js
                            headers={"X-Edited-Sections": apart, **({"X-Not-Approved": "1"} if review and not review.decision else {})})

    @app.get("/api/inbox/{week_ending}")
    def look_in_inbox(week_ending: str) -> dict[str, Any]:
        """Look for edited versions now, when a section is opened, instead of at the next automatic look. At most every two minutes."""
        week = week_of(week_ending)
        key = week.ending.isoformat()
        if not reads_inbox() or time.time() - _LOOKED.get(key, 0) < 120:
            return {"looked": False}
        _LOOKED[key] = time.time()
        inbox_ingest.ingest_week(week, inputs_root=ROOT, db_path=DB, snips_root=SNIPS, people_db=accounts.users_db(), on_word=word_from_mail)
        return {"looked": True}

    @app.post("/api/final/{week_ending}/{section}")
    async def upload_final(week_ending: str, section: str, request: Request, filename: str = "", sure: bool = False) -> dict[str, Any]:
        """The analyst's own edited file, for when it was not emailed. Sending it here is the approval of the section."""
        week, section = week_of(week_ending), section_of(section)
        data = await request.body()
        again = {"label": "Choose the file again", "do": "edited"}
        if len(data) > MAX_UPLOAD:
            raise refuse(413, card("That file is too big", f"It is {len(data) / 1048576:.1f} MB; I take up to 30 MB.", ["Check it is the right file."], tone="warn"))
        return await run_in_threadpool(settle, section, week, data, filename, sure, accounts.user_name(request), again)

    def settle(section: str, week: Week, data: bytes, filename: str, sure: bool, who: str, again: dict[str, str]) -> dict[str, Any]:
        ending = week.ending.isoformat()
        review = latest_review(section, ending)
        if review is None:
            raise refuse(409, card("There's no draft for this week yet", "I compare your version with my draft, and I haven't made one.", ["Draft the section first."], tone="warn"))
        if review.decision == REJECTED:
            raise refuse(409, card("This draft was rejected", "An edited version needs a draft that is still open.", ["Redraft the section, then send your version."], tone="warn",
                                   actions=[{"label": "Redraft", "do": f"draft:{section}"}]))
        try:
            after = edited.lines(data)
            path = weekly_export.write_weekly_report(DB, period_of(week), EXPORTS, section=section, inputs_root=ROOT)
            draft = edited.started_from(DATA, section, ending, data, path.read_bytes())
        except edited.NotWord as exc:
            raise refuse(422, card(f"I couldn't read {filename or 'that file'}", str(exc), ["Save it as a Word document (.docx) and send it again."], tone="warn", actions=[again]))
        except weekly_export.ExportNotAllowed as exc:
            raise refuse(409, card("I can't take it yet", str(exc), ["Draft the section first."], tone="warn"))
        before = edited.lines(draft)
        if not edited.changes(before, after):
            raise refuse(409, card("That's my draft, with nothing changed", "I compared it line by line and found no difference.",
                                   ["If the draft is right, approve it as it is.", "If you did edit it, check you saved it and picked the right file."], tone="info",
                                   actions=[{"label": "Approve as is", "do": "approve"}, again]))
        if edited.alike(before, after) < edited.UNLIKE and not sure:
            raise refuse(409, card(f"Is this {SECTIONS[section]['title']} for {day_text(week.ending)}?", "Very little of my draft is in this file, so it may be another section or week.",
                                   ["If it is the right file, use it anyway."], tone="warn", actions=[{"label": "Use it anyway", "do": "edited-sure"}, again]))
        if review.decision is None:
            try:
                review.decide(APPROVED, review.flagged_count)
            except ValueError as exc:
                raise refuse(409, card("I can't record that yet", str(exc), ["Say “review” and look at the draft."], tone="warn"))
            review_store.save_review(review, section=section, db_path=DB)
            _decided_by(review.run_id, who)
        keep_edited(section, ending, "uploaded", who, filename, data, draft)
        return {"result": {**summarize(latest_review(section, ending)), **edited.state(DATA, section, ending)}}

    @app.get("/api/downloads")
    def downloads() -> dict[str, Any]:
        with _HISTORY_LOCK, _downloads_db() as con:
            rows = con.execute("SELECT id, at, section, week, name, drafted_by FROM downloads ORDER BY at DESC, rowid DESC").fetchall()
        files = [{"id": i, "at": f"{at.replace(' ', 'T')}Z", "title": SECTIONS[s]["title"] if s in SECTIONS else "Whole report",
                  "week": w, "name": n, "drafted_by": by} for i, at, s, w, n, by in rows]
        # every day's MMF ranking, so an earlier day can be downloaded again
        files += [{"id": f"mmf-{m['day']}", "at": m.get("generated_at") or f"{m['day']}T00:00:00Z", "title": "MMF ranking", "week": m["day"],
                   "name": f"MMF Ranking {date.fromisoformat(m['day']).strftime('%d %B %Y').lstrip('0')}.pdf", "drafted_by": ""}
                  for m in mmf.mmf_daily.history(mmf.ROOT)]
        return {"files": sorted(files, key=lambda f: f["at"], reverse=True)}

    @app.get("/api/downloads/{key}")
    def downloaded(key: str) -> Response:
        if key.startswith("mmf-"):
            try:
                day = date.fromisoformat(key[4:])
            except ValueError:
                day = None
            data = day and mmf.mmf_daily.pdf(day, mmf.ROOT)
            if not data:
                raise refuse(404, card("I can't find that ranking", "No ranking was made for that day.", ["Make it again from the MMF ranking page."], tone="info"))
            name = f"MMF Ranking {day.strftime('%d %B %Y').lstrip('0')}.pdf"
            return Response(data, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{name}"'})
        with _HISTORY_LOCK, _downloads_db() as con:
            row = con.execute("SELECT name FROM downloads WHERE id = ?", (key,)).fetchone()
        if not row or not (DATA / "downloads" / f"{key}.docx").is_file():
            raise refuse(404, card("I can't find that file", "It is no longer kept on this machine.", ["Download the section again."], tone="info"))
        return FileResponse(DATA / "downloads" / f"{key}.docx", filename=row[0], media_type=DOCX)

    def where(week_ending: str, section: str) -> tuple[str, str]:
        return section_of(section), period_of(week_of(week_ending))

    def decided(request: Request, review: Any, decision: str) -> None:
        who = accounts.user_name(request)
        _decided_by(review.run_id, who)
        section, week = review.section.get("section", "digital_payments"), review.period.rsplit(" ", 1)[-1]
        if decision == APPROVED and not edited.state(DATA, section, week)["final"]:   # an edited version is what gets approved when there is one
            edited.keep_final(DATA, section, week, "approved", who)

    review_chat.register(app, card, refuse, where, lambda: DB,   # no email when a section is approved, only the name of who decided
                         decided, _decided_by)

    # links in emails and bookmarks made for the old pages
    def to(page: str) -> Any:
        return lambda: RedirectResponse(page)

    for old, new in (("/overview", "/"), ("/assignments", "/"), ("/mmf-ranking", "/?section=mmf"), ("/tbill-notice", "/?section=tbill"),
                     ("/tbond-notice", "/?section=tbond")):
        app.get(old)(to(new))

    @app.get("/reviews/{run_id}")
    def old_review(run_id: int) -> RedirectResponse:
        try:
            review = review_store.load_review(run_id, db_path=DB)
        except KeyError:
            return RedirectResponse("/")
        return RedirectResponse(f"/?section={review.section.get('section', 'digital_payments')}&week={review.period.rsplit(' ', 1)[-1]}")
    accounts.register(app, HERE / "static" / "index.html")
    activity.register(app, lambda: DATA / "history.db", lambda: DB)   # after sign-in, so it sees what was refused

    auto.start(sys.modules[__name__], threading.Event())
    mmf.register(app, card, refuse, lambda e: card("I couldn't read that snip", f"The reader couldn't get a fund table out of it ({user_message(e)}).", ["Send a clearer, tighter crop of just the table."], actions=[{"label": "Reload", "do": "reload"}]))
    notices.register(app, card, refuse, user_message)
    if notices.watching():
        notices.start_watch(threading.Event())
    app.mount("/", StaticFiles(directory=HERE / "static", html=True), name="static")
    return app


def file_state(section: str, week: str, run: dict[str, Any]) -> str:
    """Where a drafted section stands, in the words of the side list."""
    now = edited.state(DATA, section, week)
    if now["final"]:
        return "edited version, approved" if run.get("decision") == APPROVED else "edited version in"
    return run.get("decision") or (f"{now['handed']}, not approved" if now["handed"] else "drafted")


def _received(week: Week, slug: str) -> bool:
    return any(s["slug"] == slug and s["received"] for s in weekly_inputs.status(week, ROOT)["slots"])


def __getattr__(name: str) -> Any:   # uvicorn server:app builds the app on first use, so importing this file loads no .env
    if name == "app":
        env.load_env(quiet=True)   # here, not in create_app, so tests never read a real .env; a blank database URL set above still wins
        globals()["app"] = create_app()
        return globals()["app"]
    raise AttributeError(name)
