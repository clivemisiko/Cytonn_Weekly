from __future__ import annotations

import difflib
import hashlib
import io
import json
import logging
import re
import shutil
import sqlite3
import threading
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from docx import Document
from docx.oxml.ns import qn

# The Word files that leave the tool, and the edited versions that come back from the intake inbox or an upload.  A copy of every
# file handed out is kept and carries a mark (Word keeps it through editing and renaming), so an edited one is matched to its
# section and week and compared with what the analyst started from, not with a later redraft.

log = logging.getLogger("agentic")
_LOCK = threading.Lock()   # the scheduler and an open page may read the same email at once

MAX_UNPACKED = 200 * 1024 * 1024
UNLIKE = 0.3     # an uploaded file with less than this share of the draft's lines may be the wrong one: the analyst is asked
LIKE = 0.5       # an emailed file without the mark needs this share to be taken as the section
SAME_LINE = 0.5  # two lines this alike are one line reworded, not one removed and one added
_FIGURE = re.compile(r"\d[\d,]*(?:\.\d+)?")
_QUOTES = str.maketrans({"\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"', "\u00a0": " ", "\u2011": "-"})
IN_APP = ("Rewrote text", "Removed text", "Removed a finding")   # activity.py's words for a change made in the review


class NotWord(ValueError):
    """The file can't be read as a Word document; the message says why, for the analyst."""


def _text(node: Any) -> str:
    """A paragraph as it reads with every tracked change accepted. Word's own .text leaves tracked insertions out."""
    out = []
    for n in node.iter(qn("w:t"), qn("w:tab"), qn("w:br"), qn("w:drawing")):
        if any(a.tag in (qn("w:moveFrom"), qn("w:del")) for a in n.iterancestors()):
            continue
        # ponytail: a picture swapped for another of the same place is not seen, only one added or removed; compare image bytes if that matters
        out.append(n.text or "" if n.tag == qn("w:t") else "[picture]" if n.tag == qn("w:drawing") else " ")
    return " ".join("".join(out).split())


def lines(data: bytes) -> list[str]:
    """The document's body, one entry a paragraph and one a table row, empty ones left out."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if sum(i.file_size for i in z.infolist()) > MAX_UNPACKED:
                raise NotWord("It unpacks to far more than a report section should.")
        body = Document(io.BytesIO(data)).element.body
    except NotWord:
        raise
    except Exception as exc:  # noqa: BLE001 - python-docx raises many kinds for a file that isn't one
        raise NotWord("It didn't open as a Word document. An old .doc file or one with a password can't be read.") from exc
    out = []
    for node in body.iter(qn("w:p"), qn("w:tr")):
        if node.tag == qn("w:tr"):
            out.append(" | ".join(" ".join(filter(None, map(_text, c.iter(qn("w:p"))))) for c in node.iter(qn("w:tc"))))
        elif next(node.iterancestors(qn("w:tr")), None) is None:
            out.append(_text(node))
    return [t for t in out if t.strip(" |")]


def _key(line: str) -> str:   # Word turns quotes and spaces into its own as someone types; that is not a correction
    return line.translate(_QUOTES)


def alike(before: list[str], after: list[str]) -> float:
    """The share of the draft's lines still there word for word."""
    kept = {_key(t) for t in after}
    return sum(_key(t) in kept for t in before) / (len(before) or 1)


def changes(before: list[str], after: list[str]) -> list[dict[str, Any]]:
    """What was changed, in the document's order: {kind, before, after, figures}. ``figures`` is True when a number changed."""
    out: list[dict[str, Any]] = []

    def add(kind: str, old: str, new: str) -> None:
        out.append({"kind": kind, "before": old, "after": new, "figures": sorted(_FIGURE.findall(old)) != sorted(_FIGURE.findall(new))})

    a, b = [_key(t) for t in before], [_key(t) for t in after]
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        j = j1
        for i in range(i1, i2):   # each old line meets the first new one that is it reworded; those passed over are new
            match = next((n for n in range(j, j2) if difflib.SequenceMatcher(None, a[i], b[n], autojunk=False).ratio() >= SAME_LINE), None)
            if match is None:
                add("removed", before[i], "")
                continue
            for n in range(j, match):
                add("added", "", after[n])
            add("changed", before[i], after[match])
            j = match + 1
        for n in range(j, j2):
            add("added", "", after[n])
    for gone in [c for c in out if c["kind"] == "removed"]:   # the same line taken from one place and put in another
        put = next((c for c in out if c["kind"] == "added" and _key(c["after"]) == _key(gone["before"])), None)
        if put:
            out.remove(gone)
            put.update(kind="moved", before=gone["before"], figures=False)
    return out


def counts(found: list[dict[str, Any]]) -> dict[str, int]:
    return {**{k: sum(c["kind"] == k for c in found) for k in ("changed", "added", "removed", "moved")},
            "figures": sum(c["figures"] for c in found)}


# --- what was handed out, and what came back --------------------------------------------------------------------------

EDITED = ("emailed", "uploaded")   # how a final that is someone's own file came in; "approved" is the tool's draft as it is
_MARK = re.compile(r"cytonn-weekly-draft-([0-9a-f]{32})")   # random, so a draft from another copy of the assistant is never taken for one of ours
CORRECTIONS = ["week", "section", "final", "by", "corrections_in_file", "changed", "added", "removed", "moved", "figures", "changed_in_review"]
_NOW = "%Y-%m-%d %H:%M:%S"


def _db(root: Path) -> sqlite3.Connection:
    con = sqlite3.connect(root / "history.db")
    con.row_factory = sqlite3.Row
    con.execute("CREATE TABLE IF NOT EXISTS handed (id INTEGER PRIMARY KEY AUTOINCREMENT, section TEXT NOT NULL, week TEXT NOT NULL, "
                "at TEXT NOT NULL, how TEXT NOT NULL, email TEXT NOT NULL, mark TEXT NOT NULL, reminded TEXT)")
    con.execute("CREATE TABLE IF NOT EXISTS finals (id INTEGER PRIMARY KEY AUTOINCREMENT, section TEXT NOT NULL, week TEXT NOT NULL, "
                "at TEXT NOT NULL, how TEXT NOT NULL, who TEXT NOT NULL, name TEXT NOT NULL, sha TEXT NOT NULL, changes TEXT NOT NULL)")
    return con


def _copy(root: Path, kind: str, key: int) -> Path:
    return root / "finals" / f"{kind}-{key}.docx"


def hand_out(root: Path, section: str, week: str, path: Path, how: str = "downloaded", email: str = "") -> None:
    """Record a draft leaving the tool, ``how`` being downloaded or emailed: mark the file and keep a copy."""
    mark = uuid.uuid4().hex
    with _db(root) as con:
        key = con.execute("INSERT INTO handed (section, week, at, how, email, mark) VALUES (?, ?, datetime('now'), ?, ?, ?)",
                          (section, week, how, email.lower(), mark)).lastrowid
    try:
        doc = Document(str(path))
        doc.core_properties.keywords = f"cytonn-weekly-draft-{mark}"
        doc.save(str(path))
        _copy(root, "handed", key).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, _copy(root, "handed", key))
    except Exception as exc:  # noqa: BLE001 - the analyst still gets the file; an edited one is then matched by its text or uploaded
        log.warning("the %s draft was not marked: %s", section, type(exc).__name__)


def _copies(root: Path, since: str = "") -> list[tuple[str, str, str, bytes]]:
    """(section, week, mark, file) of each kept copy, newest first."""
    with _db(root) as con:
        rows = con.execute("SELECT id, section, week, mark FROM handed WHERE week >= ? ORDER BY id DESC", (since,)).fetchall()
    return [(r["section"], r["week"], r["mark"], _copy(root, "handed", r["id"]).read_bytes()) for r in rows if _copy(root, "handed", r["id"]).is_file()]


def _mark(data: bytes) -> str:
    found = _MARK.search(Document(io.BytesIO(data)).core_properties.keywords or "")
    return found.group(1) if found else ""


def recognise(root: Path, data: bytes, since: str = "") -> Optional[tuple[str, str, bytes]]:
    """(section, week, the draft it was made from) of an emailed Word file, or None when it is nothing to do with the tool.

    Its mark says so for certain; a file rebuilt in another program has none and is matched by its text, against drafts for weeks
    from ``since``.  A file holding two sections is somebody's whole report, not one section's final, so it is left alone."""
    after, mark = lines(data), _mark(data)
    best: dict[str, tuple[float, str, bytes]] = {}
    source = None
    for section, week, key, copy in _copies(root, since):
        if key == mark:
            source = (section, week, copy)
        score = alike(lines(copy), after)
        if score > best.get(section, (0.0,))[0]:
            best[section] = (score, week, copy)
    close = [s for s, (score, *_) in best.items() if score >= LIKE]
    if mark and not source:
        return None   # a draft of an older week, or from another copy of the assistant
    if source:
        return None if any(s != source[0] for s in close) else source
    return (close[0], *best[close[0]][1:]) if len(close) == 1 else None


def started_from(root: Path, section: str, week: str, data: bytes, fallback: bytes) -> bytes:
    """The copy an uploaded file was made from: the one it is marked with, else the closest of this week's; the newest wins a tie."""
    held = [(key, copy) for s, w, key, copy in _copies(root, week) if (s, w) == (section, week)]
    mark, after = _mark(data), lines(data)
    return next((copy for key, copy in held if key == mark), None) or max([c for _, c in held] or [fallback], key=lambda d: alike(lines(d), after))


def keep_final(root: Path, section: str, week: str, how: str, who: str, name: str = "", data: bytes = b"", draft: bytes = b"",
               found: Optional[list[dict[str, Any]]] = None, at: Optional[datetime] = None) -> bool:
    """A step in what the section's final is, the latest one standing: an emailed or uploaded file, the draft approved as it is, or
    "redrafted", which starts over.  False for an emailed file already kept."""
    sha = hashlib.sha256(data).hexdigest() if data else ""
    when = min(at or datetime.now(timezone.utc), datetime.now(timezone.utc)).astimezone(timezone.utc).strftime(_NOW)
    with _LOCK, _db(root) as con:
        if how == "emailed" and con.execute("SELECT 1 FROM finals WHERE section = ? AND week = ? AND sha = ?", (section, week, sha)).fetchone():
            return False
        key = con.execute("INSERT INTO finals (section, week, at, how, who, name, sha, changes) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                          (section, week, when, how, who, name, sha, json.dumps(found or []))).lastrowid
        if data:
            _copy(root, "final", key).parent.mkdir(parents=True, exist_ok=True)
            _copy(root, "final", key).write_bytes(data)
            _copy(root, "draft", key).write_bytes(draft)
    return True


def _latest(con: sqlite3.Connection, section: str, week: str, skip: str = "") -> Optional[sqlite3.Row]:
    """The step that stands: a redraft starts over; since then the newest edited file, else the approval of the draft as it is."""
    rows = con.execute("SELECT * FROM finals WHERE section = ? AND week = ? AND how != ? ORDER BY at DESC, id DESC", (section, week, skip)).fetchall()
    since = rows[:next((i for i, r in enumerate(rows) if r["how"] == "redrafted"), len(rows))]
    return next((r for r in since if r["how"] in EDITED), (rows or [None])[0])


def state(root: Path, section: str, week: str) -> dict[str, Any]:
    """Where the section's file stands: ``handed`` (how a draft last left with nothing settled since: "downloaded", "emailed" or "")
    and ``final`` (the edited file that is the final now, or None)."""
    with _db(root) as con:
        now = _latest(con, section, week)
        out = con.execute("SELECT how FROM handed WHERE section = ? AND week = ? AND at >= ? ORDER BY how = 'downloaded' DESC",
                          (section, week, now["at"] if now else "")).fetchone()
    if now is None or now["how"] not in EDITED:
        return {"handed": out["how"] if out and (now is None or now["how"] == "redrafted") else "", "final": None}
    found = json.loads(now["changes"])
    return {"handed": "", "final": {"id": now["id"], "how": now["how"], "who": now["who"], "name": now["name"], "at": f"{now['at'].replace(' ', 'T')}Z",
                                    "changes": found, "counts": counts(found)}}


def final_file(root: Path, final: dict[str, Any], kind: str = "final") -> Path:
    """The final itself, or with ``kind`` "draft" the tool's draft it was made from."""
    return _copy(root, kind, final["id"])


def due(root: Path, hours: int) -> list[dict[str, str]]:
    """Sections whose draft left the tool longer than ``hours`` ago, in the last three days, with nothing settled
    and no reminder yet: {section, week, how, email}.  One reminder a section and week, however often it is downloaded."""
    with _db(root) as con:
        rows = [dict(r) for r in con.execute(
            "SELECT section, week, how, email, (julianday('now') - julianday(at)) * 24 AS age FROM handed WHERE at >= datetime('now', '-3 days') "
            "AND NOT EXISTS (SELECT 1 FROM handed h WHERE h.section = handed.section AND h.week = handed.week AND h.reminded IS NOT NULL) "
            "ORDER BY how = 'emailed', id DESC")]
    out: dict[tuple[str, str], dict[str, str]] = {}
    for r in rows:
        if r["age"] >= hours and state(root, r["section"], r["week"])["handed"]:
            out.setdefault((r["section"], r["week"]), {k: r[k] for k in ("section", "week", "how", "email")})
    return list(out.values())


def reminded(root: Path, section: str, week: str) -> None:
    with _db(root) as con:
        con.execute("UPDATE handed SET reminded = datetime('now') WHERE section = ? AND week = ?", (section, week))


def corrections(root: Path) -> list[dict[str, Any]]:
    """For each week and section with a final: what the analysts corrected, in the file and in the review. Newest week first."""
    with _db(root) as con:
        keys = con.execute("SELECT DISTINCT section, week FROM finals WHERE how != 'redrafted' ORDER BY week DESC, section").fetchall()
        logged = con.execute("SELECT 1 FROM sqlite_master WHERE name = 'activity'").fetchone()
        out = []
        for section, week in keys:
            r = _latest(con, section, week, skip="redrafted")
            in_app = con.execute(f"SELECT COUNT(*) FROM activity WHERE section = ? AND week = ? AND action IN ({', '.join('?' * len(IN_APP))})",
                                 (section, week, *IN_APP)).fetchone()[0] if logged else 0
            found = counts(json.loads(r["changes"]))
            out.append({"week": week, "section": section, "final": "approved as is" if r["how"] == "approved" else f"edited file, {r['how']}",
                        "by": r["who"], "corrections_in_file": sum(found[k] for k in ("changed", "added", "removed", "moved")), **found,
                        "changed_in_review": in_app})
    return out
