from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Optional
from zoneinfo import ZoneInfo

from apscheduler.schedulers.background import BackgroundScheduler

from cytonn_weekly import auto_store
from cytonn_weekly.common import atomic
from cytonn_weekly.common import sources as source_store
from cytonn_weekly.real_estate import snips as snip_store
from cytonn_weekly.report_sections import SECTIONS, latest_runs
from cytonn_weekly.report_types import WEEKLY
from cytonn_weekly.review import store as review_store
from cytonn_weekly.weekly import analyst
from cytonn_weekly.weekly import inputs as weekly_inputs
from cytonn_weekly.weekly.week import Week, latest_friday

from api import inbox_ingest
from api.notice_watch import NoticeWatcher
from api.notify import notify_drafts_late, notify_section_request, notify_source_gaps, notify_unassigned_sections
from api.deps import Deps, provider_problem
from api.runs import ACTIVE
from api.schemas import RunRequest

log = logging.getLogger(__name__)

NAIROBI_TZ = ZoneInfo("Africa/Nairobi")

AUTO_ENABLED_ENV = "CYTONN_AUTO_DRAFT_ENABLED"
POLL_MINUTES_ENV = "CYTONN_AUTO_DRAFT_POLL_MINUTES"
NOTICE_POLL_MINUTES_ENV = "CYTONN_NOTICE_POLL_MINUTES"
MAX_RETRIES_ENV = "CYTONN_AUTO_MAX_RETRIES"
RETRY_MINUTES_ENV = "CYTONN_AUTO_RETRY_MINUTES"
START_HOUR_FRI_ENV = "CYTONN_AUTO_START_HOUR_FRI"
DP_TIME_SAT_ENV = "CYTONN_AUTO_DP_TIME_SAT"
CUTOFF_HOUR_SAT_ENV = "CYTONN_AUTO_CUTOFF_HOUR_SAT"
END_TIME_SAT_ENV = "CYTONN_AUTO_END_TIME_SAT"
GAP_ALERT_TIME_SAT_ENV = "CYTONN_AUTO_GAP_ALERT_SAT"
DRAFT_READY_TIME_SAT_ENV = "CYTONN_AUTO_DRAFT_READY_SAT"
REQUEST_TIME_FRI_ENV = "CYTONN_AUTO_REQUEST_FRI"
REMINDER_TIMES_SAT_ENV = "CYTONN_AUTO_REMINDERS_SAT"

DEFAULT_POLL_MINUTES = 30
DEFAULT_MAX_RETRIES = 3
DEFAULT_RETRY_MINUTES = 15
DEFAULT_START_HOUR_FRI = 20
DEFAULT_DP_TIME_SAT = (0, 15)
DEFAULT_CUTOFF_HOUR_SAT = 8
DEFAULT_END_TIME_SAT = (19, 30)
DEFAULT_GAP_ALERT_TIME_SAT = (18, 0)
DEFAULT_DRAFT_READY_TIME_SAT = (12, 0)
DEFAULT_REQUEST_TIME_FRI = (18, 0)
DEFAULT_REMINDER_TIMES_SAT = ((9, 0), (15, 0))
ASSIGN_STATE_FILE = "assign_emails.json"


def _int_env(name: str, default: int, low: int, high: int) -> int:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        log.warning("%s=%r is not an integer; using default %d", name, raw, default)
        return default
    if not (low <= value <= high):
        log.warning("%s=%d is outside [%d, %d]; using default %d", name, value, low, high, default)
        return default
    return value


def _hhmm_env(name: str, default: tuple[int, int]) -> tuple[int, int]:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    parts = raw.split(":")
    if len(parts) != 2:
        log.warning("%s=%r must be HH:MM; using default %02d:%02d", name, raw, default[0], default[1])
        return default
    try:
        hour, minute = int(parts[0]), int(parts[1])
    except ValueError:
        log.warning("%s=%r must be HH:MM; using default %02d:%02d", name, raw, default[0], default[1])
        return default
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        log.warning("%s=%r is out of range; using default %02d:%02d", name, raw, default[0], default[1])
        return default
    return hour, minute


def auto_enabled() -> bool:
    return (os.environ.get(AUTO_ENABLED_ENV) or "").strip() == "1"


def poll_minutes() -> int:
    return _int_env(POLL_MINUTES_ENV, DEFAULT_POLL_MINUTES, 1, 180)


def notice_poll_minutes() -> int:
    return _int_env(NOTICE_POLL_MINUTES_ENV, 15, 1, 180)


NEEDS_NO_ANALYST_INPUT = frozenset({"digital_payments"})   # drafted from public sources alone


def max_retries() -> int:
    return _int_env(MAX_RETRIES_ENV, DEFAULT_MAX_RETRIES, 1, 10)


def retry_minutes() -> int:
    return _int_env(RETRY_MINUTES_ENV, DEFAULT_RETRY_MINUTES, 1, 180)


def reminder_times() -> list[tuple[int, int]]:
    raw = (os.environ.get(REMINDER_TIMES_SAT_ENV) or "").strip()
    if not raw:
        return list(DEFAULT_REMINDER_TIMES_SAT)
    return sorted({_parse_hhmm(part.strip()) for part in raw.split(",")})


def _parse_hhmm(text: str) -> tuple[int, int]:
    try:
        hour, minute = (int(x) for x in text.split(":"))
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            return hour, minute
    except ValueError:
        pass
    log.warning("%s has %r which is not HH:MM; using %02d:%02d", REMINDER_TIMES_SAT_ENV, text, *DEFAULT_REMINDER_TIMES_SAT[0])
    return DEFAULT_REMINDER_TIMES_SAT[0]


def schedule_settings() -> dict[str, Any]:
    start_hour = _int_env(START_HOUR_FRI_ENV, DEFAULT_START_HOUR_FRI, 0, 23)
    dp_hour, dp_min = _hhmm_env(DP_TIME_SAT_ENV, DEFAULT_DP_TIME_SAT)
    cutoff_hour = _int_env(CUTOFF_HOUR_SAT_ENV, DEFAULT_CUTOFF_HOUR_SAT, 0, 23)
    end_hour, end_min = _hhmm_env(END_TIME_SAT_ENV, DEFAULT_END_TIME_SAT)
    return {
        "enabled": auto_enabled(),
        "timezone": "Africa/Nairobi",
        "poll_minutes": poll_minutes(),
        "max_retries": max_retries(),
        "retry_minutes": retry_minutes(),
        "start_fri": f"{start_hour:02d}:00",
        "dp_ready_sat": f"{dp_hour:02d}:{dp_min:02d}",
        "cutoff_sat": f"{cutoff_hour:02d}:00",
        "end_sat": f"{end_hour:02d}:{end_min:02d}",
        "gap_alert_sat": "%02d:%02d" % _hhmm_env(GAP_ALERT_TIME_SAT_ENV, DEFAULT_GAP_ALERT_TIME_SAT),
        "draft_ready_sat": "%02d:%02d" % _hhmm_env(DRAFT_READY_TIME_SAT_ENV, DEFAULT_DRAFT_READY_TIME_SAT),
        "request_fri": "%02d:%02d" % _hhmm_env(REQUEST_TIME_FRI_ENV, DEFAULT_REQUEST_TIME_FRI),
        "reminders_sat": ["%02d:%02d" % t for t in reminder_times()],
    }


def target_period(today: Optional[date] = None) -> tuple[date, str]:
    """Return ``(week_ending_friday, normalized_period)`` for the current weekly report."""
    friday = latest_friday(today or datetime.now(NAIROBI_TZ).date())
    return friday, f"Week ending {friday.isoformat()}"


def assignment_friday(today: Optional[date] = None) -> date:
    """The Friday a section assigned today is for: this week's while it is still running (Saturday counts), else the coming one."""
    today = today or datetime.now(NAIROBI_TZ).date()
    if today.weekday() == 5:
        return today - timedelta(days=1)
    return today + timedelta(days=(4 - today.weekday()) % 7)


def assign_state_path(root, week: Week):
    return weekly_inputs.week_dir(week, root) / ASSIGN_STATE_FILE


def load_assign_state(root, week: Week) -> dict[str, Any]:
    path = assign_state_path(root, week)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    data.setdefault("requested", {})
    data.setdefault("reminded", {})
    return data


def save_assign_state(root, week: Week, state: dict[str, Any]) -> None:
    atomic.write_atomic(assign_state_path(root, week), json.dumps(state, indent=1))


def mark_requested(root, week: Week, slug: str, when: datetime) -> None:
    """Record that a section's analyst has been told what to send, so the Friday request does not repeat the assigned email."""
    state = load_assign_state(root, week)
    state["requested"].setdefault(slug, when.isoformat(timespec="seconds"))
    save_assign_state(root, week, state)


def sent_files(slug: str, week: Week, root, snips_dir) -> dict[str, str]:
    """{sha256: name} of the week's files people sent that a draft of this section reads; what the tool fetches is left out."""
    files = {}
    for entry in weekly_inputs.read_manifest(week, root).values():
        slot = weekly_inputs.BY_SLUG.get(entry.get("slot"))
        if slot and slug in slot.sections and entry.get("matches") and not entry.get("fetched_from"):
            files[entry["sha256"]] = slot.title
    if slug in analyst.WORKBOOKS:   # what the analysts typed (or the tool fetched into the form) is an input too
        form = analyst.usable_form(analyst.read_form(week, root))
        mine = {k: v for k, v in {**form["fields"], **form["tables"]}.items() if (analyst.FIELDS.get(k) or analyst.TABLES[k]).section == slug}
        if mine:
            files[hashlib.sha256(json.dumps(mine, sort_keys=True, default=str).encode()).hexdigest()] = "typed figures"
    if slug == "real_estate":
        files |= {s["hash"]: "Real Estate snips" for s in snip_store.list_snips(week.ending, snips_dir) if s["confirmed"]}
    return files


def late_files(review: Any, slug: str, week: Week, root, snips_dir) -> list[str]:
    """Names of the files that arrived, or were replaced, after this draft began; [] for a draft that kept no list."""
    used = review.section.get("drafted_from")
    if used is None:
        return []
    return sorted({name for sha, name in sent_files(slug, week, root, snips_dir).items() if sha not in used["files"]})


def untouched(review: Any) -> bool:
    """An automatic draft nobody has worked on: no decision, no item answered, no wording changed."""
    return bool((review.section.get("drafted_from") or {}).get("automatic")) and not review.decision and not any(
        i.resolution for i in review.review_items) and not any(b.get("edits") for b in review.section.get("blocks", []))


def missing_sources(slug: str, week: Week, root, snips_dir, *, analyst_only: bool = False) -> list[str]:
    """Plain names of the required sources a section still lacks for ``week`` (files are checked by name, never parsed).
    ``analyst_only`` leaves out what the tool fetches itself (the CBK Weekly Bulletin), which nobody is asked to send."""
    folder = weekly_inputs.week_dir(week, root)
    missing: list[str] = []
    if not analyst_only and slug in ("fixed_income", "equities") and not (folder / "cbk_bulletin.pdf").is_file():
        missing.append(weekly_inputs.BY_SLUG[weekly_inputs.CBK_BULLETIN].title)
    if slug == "fixed_income" and not (folder / "fi_workbook.xlsx").is_file():
        missing.append(weekly_inputs.BY_SLUG[weekly_inputs.FI_WORKBOOK].title)
    if slug == "equities":
        if not (folder / "equities_workbook.xlsx").is_file():
            missing.append(weekly_inputs.BY_SLUG[weekly_inputs.EQUITIES_WORKBOOK].title)
        days = [d for d in week.trading_days if not (folder / f"kcb_daily_{d.isoformat()}.pdf").is_file()]
        if days:
            missing.append("KCB IB daily trading report for " + ", ".join(f"{d:%a %d %b}" for d in days))
    if slug == "real_estate" and not snip_store.list_snips(week.ending, snips_dir):
        missing.append("Real Estate snips")
    return missing


class AutoScheduler:
    """Periodic weekly auto-draft orchestrator running inside the single FastAPI process."""

    def __init__(
        self,
        deps: Deps,
        *,
        now_fn: Optional[Callable[[], datetime]] = None,
        ingest_fn: Optional[Callable[..., dict[str, Any]]] = None,
    ) -> None:
        self._deps = deps
        # where accounts and assignments are kept, when that is not where reviews are (the assistant)
        self._people = deps.people_db if hasattr(deps, "people_db") else getattr(deps, "db_path", None)
        self._now_fn = now_fn or (lambda: datetime.now(NAIROBI_TZ))
        self._ingest_fn = ingest_fn or inbox_ingest.ingest_week
        self._lock = threading.Lock()
        self._scheduler: Optional[BackgroundScheduler] = None
        self.notice_watcher = NoticeWatcher(deps, now_fn=now_fn)

    def start(self) -> None:
        """Start the APScheduler background loop when CYTONN_AUTO_DRAFT_ENABLED=1."""
        if not auto_enabled():
            log.info("auto-draft scheduler disabled (%s != 1)", AUTO_ENABLED_ENV)
            return
        if self._scheduler is not None:
            return
        minutes = poll_minutes()
        scheduler = BackgroundScheduler(timezone=NAIROBI_TZ)
        scheduler.add_job(
            self.tick,
            trigger="interval",
            minutes=minutes,
            id="weekly_auto_draft",
            max_instances=1,
            coalesce=True,
        )
        scheduler.add_job(
            self.notice_watcher.tick,
            trigger="interval",
            minutes=notice_poll_minutes(),
            id="auction_notices",
            max_instances=1,
            coalesce=True,
        )
        scheduler.start()
        self._scheduler = scheduler
        log.info("auto-draft scheduler started (every %d min, Africa/Nairobi)", minutes)

    def stop(self) -> None:
        if self._scheduler is not None:
            self._scheduler.shutdown(wait=False)
            self._scheduler = None

    def next_run_at(self) -> Optional[str]:
        if self._scheduler is None:
            return None
        job = self._scheduler.get_job("weekly_auto_draft")
        if job is None or job.next_run_time is None:
            return None
        return job.next_run_time.isoformat()

    def _window_bounds(self, friday: date) -> tuple[datetime, datetime, datetime, datetime]:
        cfg = schedule_settings()
        start_h = int(str(cfg["start_fri"]).split(":")[0])
        dp_h, dp_m = (int(x) for x in str(cfg["dp_ready_sat"]).split(":"))
        cutoff_h = int(str(cfg["cutoff_sat"]).split(":")[0])
        end_h, end_m = (int(x) for x in str(cfg["end_sat"]).split(":"))
        saturday = friday + timedelta(days=1)
        return (
            datetime(friday.year, friday.month, friday.day, start_h, 0, tzinfo=NAIROBI_TZ),
            datetime(saturday.year, saturday.month, saturday.day, dp_h, dp_m, tzinfo=NAIROBI_TZ),
            datetime(saturday.year, saturday.month, saturday.day, cutoff_h, 0, tzinfo=NAIROBI_TZ),
            datetime(saturday.year, saturday.month, saturday.day, end_h, end_m, tzinfo=NAIROBI_TZ),
        )

    def _probe_bulletin(self, week: Week) -> bool:
        """Check whether Friday's CBK Weekly Bulletin is published yet and cache it if fetched."""
        try:
            data, url = self._deps.fetch_bulletin(week.ending)
        except Exception as exc:  # noqa: BLE001 - not yet published or transient fetch error
            log.debug("CBK bulletin probe for %s not ready: %s", week.ending, type(exc).__name__)
            return False
        try:
            weekly_inputs.store(
                week,
                weekly_inputs.CBK_BULLETIN,
                data,
                url.rsplit("/", 1)[-1],
                self._deps.root,
                fetched_from=url,
            )
        except Exception as exc:  # noqa: BLE001 - still proceed even if store check fails
            log.warning("CBK bulletin probe fetched %s but store failed: %s", week.ending, type(exc).__name__)
            return False
        return True

    def _redraft_due(self, slug: str, week: Week, period: str) -> bool:
        """The saved draft is automatic, nobody has worked on it, and a file it did not have has arrived since."""
        review = review_store.load_latest_review(slug, report_type=WEEKLY, period=period, db_path=self._deps.db_path)
        return review is not None and untouched(review) and bool(
            late_files(review, slug, week, self._deps.root, self._deps.snips_dir))

    def _request_emails(self, week: Week, period: str, local_now: datetime) -> None:
        """From the Friday request time to the end of the window: remind each assigned analyst to draft, and again on
        Saturday while there is no draft, and ask the reviewers to assign every section nobody has."""
        req_h, req_m = (int(x) for x in str(schedule_settings()["request_fri"]).split(":"))
        start = datetime(week.ending.year, week.ending.month, week.ending.day, req_h, req_m, tzinfo=NAIROBI_TZ)
        if local_now < start or local_now > self._window_bounds(week.ending)[3]:
            return
        root = self._deps.root
        state = load_assign_state(root, week)
        reviews = latest_runs(self._deps.db_path, WEEKLY, period)
        assigned = {a["slug"]: (a["current_analyst"] or "").lower() for a in auto_store.list_assignments(self._people)}
        users = {u["email"].lower(): u for u in auto_store.list_users_for_notification(self._people)}
        saturday = week.ending + timedelta(days=1)
        due = [f"{h:02d}:{m:02d}" for h, m in reminder_times()
               if local_now >= datetime(saturday.year, saturday.month, saturday.day, h, m, tzinfo=NAIROBI_TZ)]
        due = [key for key in due if key not in state["reminded"]]
        unassigned: list[str] = []
        changed = False
        for spec in SECTIONS:
            if spec.slug in reviews or spec.needs_topic:
                continue
            user = users.get(assigned.get(spec.slug, ""))
            if user is None:
                unassigned.append(spec.title)
                continue
            if spec.slug in NEEDS_NO_ANALYST_INPUT:
                continue   # nothing for the analyst to give it: they are emailed when the draft is ready, not asked to start
            first = spec.slug not in state["requested"]
            if not first and not due:
                continue
            sent = notify_section_request(
                analyst=user, section_title=spec.title, slug=spec.slug, period=period,
                reminder=not first, send_email=self._deps.send_email,
            )
            if sent and first:
                state["requested"][spec.slug] = local_now.isoformat(timespec="seconds")
                changed = True
        for key in due:
            state["reminded"][key] = local_now.isoformat(timespec="seconds")
            changed = True
        if unassigned and "reviewers_asked" not in state:
            if notify_unassigned_sections(self._people, period=period, titles=unassigned, send_email=self._deps.send_email):
                state["reviewers_asked"] = local_now.isoformat(timespec="seconds")
                changed = True
        if changed:
            save_assign_state(root, week, state)

    def _gap_alert(self, week: Week, period: str, local_now: datetime) -> None:
        """At the Saturday check time, email once per week which sources are still missing for unfinished sections."""
        alert_h, alert_m = (int(x) for x in str(schedule_settings()["gap_alert_sat"]).split(":"))
        saturday = week.ending + timedelta(days=1)
        if local_now < datetime(saturday.year, saturday.month, saturday.day, alert_h, alert_m, tzinfo=NAIROBI_TZ):
            return
        marker = weekly_inputs.week_dir(week, self._deps.root) / "gap_alert.json"
        if marker.is_file():
            return
        reviews = latest_runs(self._deps.db_path, WEEKLY, period)
        gaps: dict[str, dict[str, Any]] = {}
        for spec in SECTIONS:
            if spec.needs_topic or spec.slug in reviews:
                continue
            missing = missing_sources(spec.slug, week, self._deps.root, self._deps.snips_dir)
            if missing:
                gaps[spec.slug] = {"title": spec.title, "missing": missing}
        if not gaps:
            return
        sent = notify_source_gaps(self._people, period=period, gaps=gaps, send_email=self._deps.send_email)
        if sent:  # an unsent alert is tried again on the next tick
            atomic.write_atomic(marker, json.dumps({"sent_at": local_now.isoformat(timespec="seconds"), "gaps": gaps}, indent=1))
        else:
            log.warning("source-gap alert for %s could not be sent; will retry", period)

    def _late_alert(self, week: Week, period: str, local_now: datetime) -> None:
        """At the Saturday draft-ready time, email once per week which section drafts are still not finished."""
        ready_h, ready_m = (int(x) for x in str(schedule_settings()["draft_ready_sat"]).split(":"))
        saturday = week.ending + timedelta(days=1)
        if local_now < datetime(saturday.year, saturday.month, saturday.day, ready_h, ready_m, tzinfo=NAIROBI_TZ):
            return
        marker = weekly_inputs.week_dir(week, self._deps.root) / "draft_late_alert.json"
        if marker.is_file():
            return
        reviews = latest_runs(self._deps.db_path, WEEKLY, period)
        records = auto_store.list_auto_runs(WEEKLY, period, self._deps.db_path)
        late: dict[str, dict[str, Any]] = {}
        for spec in SECTIONS:
            if spec.needs_topic or spec.slug in reviews:
                continue
            record = records.get(spec.slug)
            late[spec.slug] = {
                "title": spec.title,
                "status": record["status"] if record else "not started",
                "detail": record.get("last_error") if record else None,
            }
        if not late:
            return
        sent = notify_drafts_late(self._people, period=period, late=late, send_email=self._deps.send_email)
        if sent:  # an unsent alert is tried again on the next tick
            atomic.write_atomic(marker, json.dumps({"sent_at": local_now.isoformat(timespec="seconds"), "late": late}, indent=1))
        else:
            log.warning("late-draft alert for %s could not be sent; will retry", period)

    def _section_ready(
        self,
        slug: str,
        week: Week,
        local_now: datetime,
        dp_ready_at: datetime,
        cutoff_at: datetime,
        *,
        force: bool,
    ) -> bool:
        if force or local_now >= cutoff_at:
            return True
        if slug == "digital_payments":
            return local_now >= dp_ready_at
        if slug == "fixed_income":
            inputs = weekly_inputs.WeeklyInputs(week, self._deps.root)
            return (inputs.bulletin is not None or self._probe_bulletin(week)) and inputs.fi_book is not None
        if slug == "equities":
            inputs = weekly_inputs.WeeklyInputs(week, self._deps.root)
            return inputs.equities_book is not None and week.as_at in inputs.kcb_daily
        if slug == "real_estate":
            return bool(snip_store.list_snips(week.ending, self._deps.snips_dir)
                        or any(source_store.list_for(label, week.ending) for label in snip_store.LIVE.values()))
        return False

    def tick(self, *, now: Optional[datetime] = None, force: bool = False) -> list[dict[str, Any]]:
        """Poll inbox inputs for the current week, then enqueue any ready weekly sections."""
        with self._lock:
            local_now = (now or self._now_fn()).astimezone(NAIROBI_TZ)
            friday, period = target_period(local_now.date())
            week = Week(friday)
            try:
                self._ingest_fn(week, inputs_root=self._deps.root, db_path=self._deps.db_path, snips_root=self._deps.snips_dir)
            except Exception as exc:  # noqa: BLE001 - ingestion glitches never stop drafting
                log.warning("inbox ingestion error for %s: %s", period, type(exc).__name__)

            if not force:
                try:
                    self._request_emails(week, period, local_now)
                except Exception as exc:  # noqa: BLE001 - a request-email glitch never stops drafting
                    log.warning("assignment request email error for %s: %s", period, type(exc).__name__)

            window_start, dp_ready_at, cutoff_at, window_end = self._window_bounds(friday)
            if not force and not (window_start <= local_now <= window_end):
                return list(auto_store.list_auto_runs(WEEKLY, period, self._deps.db_path).values())

            if not force:
                try:
                    self._gap_alert(week, period, local_now)
                except Exception as exc:  # noqa: BLE001 - an alert glitch never stops drafting
                    log.warning("source-gap alert error for %s: %s", period, type(exc).__name__)
                try:
                    self._late_alert(week, period, local_now)
                except Exception as exc:  # noqa: BLE001 - an alert glitch never stops drafting
                    log.warning("late-draft alert error for %s: %s", period, type(exc).__name__)

            problem = provider_problem()
            if problem:
                log.warning("auto-draft skipped for %s: %s", period, problem)
                return list(auto_store.list_auto_runs(WEEKLY, period, self._deps.db_path).values())

            existing_reviews = latest_runs(self._deps.db_path, WEEKLY, period)
            records = auto_store.list_auto_runs(WEEKLY, period, self._deps.db_path)
            retries_cap = max_retries()
            utc_now = local_now.astimezone(timezone.utc)

            for spec in SECTIONS:
                slug = spec.slug
                record = records.get(slug)

                if slug in existing_reviews and not self._redraft_due(slug, week, period):
                    review_row = existing_reviews[slug]
                    if record is None or record["status"] != "finished":
                        auto_store.upsert_auto_run(
                            WEEKLY,
                            period,
                            slug,
                            status="finished",
                            run_id=record["run_id"] if record else None,
                            review_id=review_row["run_id"],
                            db_path=self._deps.db_path,
                        )
                    continue

                if spec.needs_topic:
                    if record is None or record["status"] != "skipped":
                        auto_store.upsert_auto_run(
                            WEEKLY,
                            period,
                            slug,
                            status="skipped",
                            last_error="Skipped: Focus of the Week requires an analyst-supplied topic.",
                            db_path=self._deps.db_path,
                        )
                    continue

                active_run_id = self._deps.runs.running_id(WEEKLY, period, slug)
                if active_run_id is not None:
                    active_run = self._deps.runs.get(active_run_id)
                    if active_run is not None and active_run.status in ACTIVE:
                        continue

                if record is not None and record["status"] == "failed":
                    if not force:
                        if record["attempts"] >= retries_cap:
                            continue
                        next_retry = record.get("next_retry_at")
                        if next_retry and utc_now < datetime.fromisoformat(next_retry):
                            continue

                if not self._section_ready(slug, week, local_now, dp_ready_at, cutoff_at, force=force):
                    if record is None:
                        auto_store.upsert_auto_run(
                            WEEKLY,
                            period,
                            slug,
                            status="pending",
                            db_path=self._deps.db_path,
                        )
                    continue

                attempts = (record["attempts"] if record and record["status"] != "finished" else 0) + 1   # a redraft has its own tries
                def _record_started(run, *, _slug=slug, _attempts=attempts):
                    auto_store.upsert_auto_run(
                        WEEKLY,
                        period,
                        _slug,
                        status=run.status,
                        run_id=run.run_id,
                        attempts=_attempts,
                        last_error=None,
                        next_retry_at=None,
                        clear_notified=True,
                        db_path=self._deps.db_path,
                    )

                try:
                    self._deps.enqueue_run(
                        RunRequest(section=slug, report_type=WEEKLY, period=period),
                        is_auto=True,
                        on_registered=_record_started,
                    )
                except Exception as exc:  # noqa: BLE001 - keep other sections moving if one enqueue refuses
                    log.warning("auto-draft could not enqueue %s for %s: %s", slug, period, type(exc).__name__)
                    auto_store.upsert_auto_run(
                        WEEKLY,
                        period,
                        slug,
                        status="failed",
                        attempts=attempts,
                        last_error=str(exc),
                        next_retry_at=(utc_now + timedelta(minutes=retry_minutes())).isoformat(timespec="seconds")
                        if attempts < retries_cap else None,
                        clear_notified=True,
                        db_path=self._deps.db_path,
                    )
                    continue

            return list(auto_store.list_auto_runs(WEEKLY, period, self._deps.db_path).values())
