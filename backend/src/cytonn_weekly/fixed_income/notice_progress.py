from __future__ import annotations

import time
from contextlib import contextmanager
from typing import Any, Callable, Iterator, Optional


class Progress:
    """The steps a notice check really takes, in order, each running, done, failed or skipped, with a plain detail.

    ``sink`` hears the whole list after every change, so a page can show it live; nothing is invented, a step is
    only ever recorded by the code that does it."""

    def __init__(self, sink: Optional[Callable[[list[dict[str, Any]]], None]] = None) -> None:
        self.steps: list[dict[str, Any]] = []
        self._sink = sink

    def _emit(self) -> None:
        if self._sink is not None:
            self._sink([dict(s) for s in self.steps])

    @contextmanager
    def step(self, label: str) -> Iterator[dict[str, Any]]:
        entry = {"label": label, "status": "running", "detail": "", "seconds": 0.0}
        self.steps.append(entry)
        started = time.monotonic()
        self._emit()
        try:
            yield entry
        except BaseException as exc:
            entry.update(status="failed", detail=entry["detail"] or str(exc)[:300], seconds=round(time.monotonic() - started, 1))
            self._emit()
            raise
        else:
            if entry["status"] == "running":
                entry["status"] = "done"
            entry["seconds"] = round(time.monotonic() - started, 1)
            self._emit()

    def note(self, label: str, status: str, detail: str = "") -> None:
        self.steps.append({"label": label, "status": status, "detail": detail, "seconds": 0.0})
        self._emit()
