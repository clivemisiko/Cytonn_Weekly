from __future__ import annotations

import logging
import threading
from datetime import date, datetime, timedelta
from typing import Any, Callable, Optional
from zoneinfo import ZoneInfo

from cytonn_weekly import auto_store
from cytonn_weekly.fixed_income import cbk_auctions, net_borrowing, notice_store
from cytonn_weekly.fixed_income import weekly as fiw
from cytonn_weekly.fixed_income.notice_progress import Progress
from cytonn_weekly.weekly.inputs import WeeklyInputs
from cytonn_weekly.weekly.week import week_for

from api.deps import Deps, failure_message
from api.notify import notify_auction_notice, notify_unplaced_results

log = logging.getLogger(__name__)

NAIROBI_TZ = ZoneInfo("Africa/Nairobi")
FIRST_HOUR, LAST_HOUR = 7, 23   # CBK posts results at varying times, some late in the evening
LOOKBACK_DAYS = 3               # an auction older than this is not announced by the watcher; the page still makes it on request
LOOKAHEAD_DAYS = 7              # a result file is named by its value date, which falls days after the auction (Thursday's T-bills settle on Monday)


class NoticeWatcher:
    """Looks for newly published T-bond and T-bill results on weekdays, drafts each notice and emails the Fixed Income analyst."""

    def __init__(self, deps: Deps, *, now_fn: Optional[Callable[[], datetime]] = None) -> None:
        self._deps = deps
        self._now_fn = now_fn or (lambda: datetime.now(NAIROBI_TZ))
        self._lock = threading.Lock()
        self._urls: dict[str, set[str]] = {}

    def _fetchers(self) -> fiw.Fetchers:
        return self._deps.fi_fetchers or fiw.Fetchers()

    def _record(self, kind: str, when: datetime, state: str, detail: str) -> None:
        try:
            notice_store.record_check(kind, self._deps.root, when, state, detail)
        except Exception as exc:  # noqa: BLE001 - a status that cannot be written never stops the watch
            log.warning("could not record the %s watch status: %s", kind, type(exc).__name__)

    def _published_all(self, kind: str, today: date, folder: Any) -> list[str]:
        """Every value date CBK has published in the last few days, whether emailed or not."""
        fetchers, start, end = self._fetchers(), today - timedelta(days=LOOKBACK_DAYS), today + timedelta(days=LOOKAHEAD_DAYS)
        if kind == "tbond":
            tbonds = fetchers.tbonds
            if self._deps.fi_fetchers is None:   # the real CBK: read through the kept files, so a repeated look downloads nothing
                tbonds = lambda s, e: cbk_auctions.fetch_period_tbonds(s, e, get=net_borrowing.ResultsCache(folder).get)
            auctions = [a for a in tbonds(start, end).get("auctions", []) if a.get("kind") in ("primary", "switch")]
        else:
            auctions = fetchers.tbill_results(start, end, folder).get("auctions", [])
        self._urls[kind] = {a["url"] for a in auctions if a.get("url")}
        return sorted({a["value_date"] for a in auctions if not a.get("error")})

    def _published(self, kind: str, today: date, folder: Any) -> list[str]:
        """Value dates of the auctions nobody has been emailed about yet."""
        return [v for v in self._published_all(kind, today, folder) if not notice_store.was_sent(kind, v, self._deps.root)]

    def _link_check(self, kind: str, local: datetime) -> None:
        """Safety net: a results file CBK lists that the date-based look did not account for is reported to the admins once.

        The look above finds auctions by the date in a file's name or list row. If CBK renames files so that no date can be
        read, that look sees nothing, and this notices the new link anyway."""
        try:
            links = self._fetchers().result_links(kind)
        except Exception as exc:  # noqa: BLE001 - the safety net never stops the watch
            log.warning("%s result list could not be read for the link check: %s", kind, type(exc).__name__)
            return
        root = self._deps.root
        handled = notice_store.handled_links(kind, root)
        if handled is None:
            notice_store.mark_links_handled(kind, links, root, local)
            return
        known = self._urls.get(kind, set())
        fresh = [u for u in links if u not in handled]
        unplaced = [u for u in fresh if u not in known and not (kind == "tbond" and cbk_auctions.link_kind(u) in ("tap", "buyback"))]
        if unplaced:
            title = notice_store.TITLES[kind]
            log.warning("%s: %d new CBK results file(s) could not be placed by date", kind, len(unplaced))
            notify_unplaced_results(self._deps.db_path, kind_title=title, urls=unplaced, send_email=self._deps.send_email)
            self._record(kind, local, "unplaced",
                         f"CBK listed {len(unplaced)} new results file(s) the watch could not place by date; the admins were emailed. "
                         "Check them by hand on this page.")
        if fresh:
            notice_store.mark_links_handled(kind, fresh, root, local)

    def _tick_kind(self, kind: str, module: Any, today: date, folder: Any, local: datetime, sent: list[str]) -> bool:
        """One look for one kind; False when the look itself failed (the link check is then skipped)."""
        try:
            if not notice_store.bootstrap_done(kind, self._deps.root):
                found = self._published_all(kind, today, folder)
                notice_store.bootstrap_kind(kind, found, self._deps.root, local)
                log.info("notice bootstrap for %s: %d existing auction(s) marked as seen, not emailed", kind, len(found))
                self._record(kind, local, "waiting", f"First look after start: {len(found)} result(s) already on CBK were marked as seen.")
                return True
            fresh = self._published(kind, today, folder)
            if not fresh:
                self._record(kind, local, "waiting", "Nothing new on CBK.")
                return True
            result = module.build_notices(today, folder, self._fetchers(), Progress())
        except Exception as exc:  # noqa: BLE001 - tried again on the next tick
            log.warning("%s notice check failed: %s", kind, type(exc).__name__)
            self._record(kind, local, "error", failure_message(exc))
            return False
        for notice in result["notices"]:
            value_date = notice["value_date"]
            if value_date not in fresh:
                continue
            path = notice_store.save_docx(kind, notice, self._deps.root)
            to = [r["email"] for r in auto_store.section_recipients("fixed_income", self._deps.db_path)]
            ok = notify_auction_notice(
                self._deps.db_path, kind=kind, notice=notice, docx_path=path,
                warnings=result["warnings"], send_email=self._deps.send_email,
            )
            if ok:
                notice_store.mark_sent(kind, value_date, to, self._deps.root, local)
                sent.append(f"{kind}:{value_date}")
                self._record(kind, local, "emailed", f"Result for {value_date} found and emailed.")
            else:
                log.warning("%s notice for %s could not be emailed; will retry", kind, value_date)
                self._record(kind, local, "email_failed",
                             f"Result for {value_date} found and the Word file made, but the email could not be sent. It is tried again at the next look.")
        return True

    def tick(self, *, now: Optional[datetime] = None) -> list[str]:
        """One look at CBK for each notice; returns what was emailed, as ``kind:value_date``."""
        with self._lock:
            local = (now or self._now_fn()).astimezone(NAIROBI_TZ)
            if local.weekday() > 4 or not (FIRST_HOUR <= local.hour <= LAST_HOUR):
                return []
            today = local.date()
            folder = WeeklyInputs(week_for(None, today), self._deps.root).results_dir
            sent: list[str] = []
            for kind, module in notice_store.MODULES.items():
                if self._tick_kind(kind, module, today, folder, local, sent):
                    self._link_check(kind, local)
            return sent
