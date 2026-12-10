from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from cytonn_weekly.common import atomic
from cytonn_weekly.fixed_income import tbill_notice, tbond_notice
from cytonn_weekly.weekly.inputs import inputs_root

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
    return f"{kind}:{value_date}" in load_sent(root)
