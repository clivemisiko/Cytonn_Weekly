from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Optional
from zoneinfo import ZoneInfo

from cytonn_weekly.common import atomic
from cytonn_weekly.fixed_income import tbill_notice, tbond_notice
from cytonn_weekly.weekly.inputs import inputs_root

NAIROBI_TZ = ZoneInfo("Africa/Nairobi")
MODULES = {"tbond": tbond_notice, "tbill": tbill_notice}
TITLES = {"tbond": "T-bond results", "tbill": "T-bill performance"}


def directory(root: Optional[Path]) -> Path:
    return inputs_root(root).parent / "notices"


def docx_path(kind: str, value_date: str, root: Optional[Path]) -> Path:
    return directory(root) / f"{kind}_{value_date}.docx"


def save_docx(kind: str, notice: dict[str, Any], root: Optional[Path]) -> Path:
    path = docx_path(kind, notice["value_date"], root)
    atomic.write_atomic(path, MODULES[kind].write_docx(notice))
    return path


def _sent_file(root: Optional[Path]) -> Path:
    return directory(root) / "sent.json"


def load_sent(root: Optional[Path]) -> dict[str, Any]:
    try:
        return json.loads(_sent_file(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def mark_sent(kind: str, value_date: str, recipients: list[str], root: Optional[Path], when: datetime) -> None:
    sent = load_sent(root)
    sent[f"{kind}:{value_date}"] = {"sent_at": when.isoformat(timespec="seconds"), "to": recipients}
    atomic.write_atomic(_sent_file(root), json.dumps(sent, indent=1))


def was_sent(kind: str, value_date: str, root: Optional[Path]) -> bool:
    if f"{kind}:{value_date}" in load_sent(root):
        return True
    return value_date in (load_bootstrap(root).get(kind) or {}).get("seen", [])


def _bootstrap_file(root: Optional[Path]) -> Path:
    return directory(root) / "bootstrap.json"


def load_bootstrap(root: Optional[Path]) -> dict[str, Any]:
    try:
        return json.loads(_bootstrap_file(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def bootstrap_done(kind: str, root: Optional[Path]) -> bool:
    return kind in load_bootstrap(root)


def bootstrap_kind(kind: str, value_dates: list[str], root: Optional[Path], when: datetime) -> None:
    """Mark everything already published as seen on first start, so only later publications trigger an email."""
    boot = load_bootstrap(root)
    boot[kind] = {"at": when.isoformat(timespec="seconds"), "seen": sorted(set(value_dates))}
    atomic.write_atomic(_bootstrap_file(root), json.dumps(boot, indent=1))


def _checks_file(root: Optional[Path]) -> Path:
    return directory(root) / "watch_status.json"


def load_checks(root: Optional[Path]) -> dict[str, Any]:
    try:
        return json.loads(_checks_file(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def record_check(kind: str, root: Optional[Path], when: datetime, state: str, detail: str) -> None:
    """The outcome of the watcher's latest look at CBK for one kind, shown on the notice page."""
    checks = load_checks(root)
    checks[kind] = {"at": when.isoformat(timespec="seconds"), "state": state, "detail": detail[:300]}
    atomic.write_atomic(_checks_file(root), json.dumps(checks, indent=1))


def _links_file(root: Optional[Path]) -> Path:
    return directory(root) / "links.json"


def load_links(root: Optional[Path]) -> dict[str, Any]:
    try:
        return json.loads(_links_file(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def handled_links(kind: str, root: Optional[Path]) -> Optional[set[str]]:
    """Result file links already dealt with for this kind, or None before the first look at CBK's list."""
    record = load_links(root).get(kind)
    return None if record is None else set(record.get("handled", []))


def mark_links_handled(kind: str, urls: list[str], root: Optional[Path], when: datetime) -> None:
    links = load_links(root)
    record = links.get(kind) or {"at": when.isoformat(timespec="seconds"), "handled": []}
    record["handled"] = sorted(set(record["handled"]) | set(urls))
    links[kind] = record
    atomic.write_atomic(_links_file(root), json.dumps(links, indent=1))


def history(kind: str, root: Optional[Path]) -> list[dict[str, Any]]:
    """Every saved notice of one kind, newest value date first, with when and to whom it was emailed (None if never)."""
    sent = load_sent(root)
    rows = []
    for path in directory(root).glob(f"{kind}_*.docx"):
        value_date = path.stem[len(kind) + 1:]
        record = sent.get(f"{kind}:{value_date}") or {}
        rows.append({
            "value_date": value_date,
            "saved_at": datetime.fromtimestamp(path.stat().st_mtime, NAIROBI_TZ).isoformat(timespec="seconds"),
            "emailed_at": record.get("sent_at"),
            "emailed_to": record.get("to") or [],
        })
    return sorted(rows, key=lambda r: r["value_date"], reverse=True)
