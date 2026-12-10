import logging
import os
import threading
from collections import deque
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Optional
from fastapi import HTTPException
from cytonn_weekly import auto_store, run_cost
from cytonn_weekly.charts import store as chart_store
from cytonn_weekly.common import gather as source_gather
from cytonn_weekly.common import sources as source_store
from cytonn_weekly.common.run_events import RUN_STARTED, SOURCE_FAILED, SOURCE_FINISHED, SOURCE_STARTED, current_observer, describe, frames, redact, review_counts, safe_describe, user_message
from cytonn_weekly.review import store as review_store
from cytonn_weekly.review.model import CoordinatorReview
from cytonn_weekly.drafting.factory import ENV_VAR as PROVIDER_ENV_VAR
from cytonn_weekly.drafting.factory import ANTHROPIC_REMOVED, NOT_CONFIGURED
from cytonn_weekly.drafting.local import EXA_KEY_ENV_VAR, EXA_KEY_MISSING, SearchKeyError
from cytonn_weekly.focus.review_run import clean_sections, clean_topic
from cytonn_weekly import db as database
from cytonn_weekly import notable
from cytonn_weekly.drafting import bedrock as bedrock_provider
from cytonn_weekly.drafting.base import NothingDrafted
from cytonn_weekly.report_sections import DraftContext, SectionSpec, companion_kinds, section_slug, spec_for
from cytonn_weekly.source_pieces import pieces_for
from cytonn_weekly.report_types import COMPANION, TYPES, WEEKLY, PeriodError, normalize_period, week_ending_of
from cytonn_weekly.weekly import analyst as weekly_analyst
from cytonn_weekly.history import weekly as history_weekly
from cytonn_weekly.weekly.fetched_items import FETCHERS
from cytonn_weekly.weekly.week import NotAFriday, Week, latest_friday
from api.problems import ProblemError
from api.chat import Chat
from api.draft_slot import Claim, DraftBusy, DraftSlot, busy_message, draft_concurrency, draft_queue_max
from api.notify import notify_cost_alert, notify_section_failed, notify_section_finished
from api.runs import ACTIVE, RUNNING, Run, RunAlreadyRunning, RunRegistry
from cytonn_weekly.run_store import RunStore
from api.serialize import DEV_MODE_LABEL, is_dev_draft, serialize_review
from api.schemas import DraftRequest, RunRequest

log = logging.getLogger(__name__)

DISCARDED_AS_STUCK = (
    "This draft ran so long that it was treated as stuck, and a newer draft replaced it. Its result was not saved. "
    "Open the section to see the newer draft."
)

PROVIDERS = ("bedrock", "local")
SECTIONS_REQUIRED = (
    "With Amazon Bedrock the model searches nothing, so it cannot propose the section titles from the topic alone. Type "
    "the section titles for this Focus (one a line, up to 8), supply the pages to read for each, then start the draft.")


NOT_CONFIGURED_LABEL = "not configured"


def configured_provider() -> str:
    """The provider the server was told to use; "" when the variable is unset or blank."""
    return (os.environ.get(PROVIDER_ENV_VAR) or "").strip().lower()


def provider_label() -> str:
    """What the screen shows and sends back as the provider: the name, or "not configured"."""
    return configured_provider() or NOT_CONFIGURED_LABEL


def failure_message(exc: BaseException) -> str:
    """Why a run stopped, as one line for the screen: the error's own message, no traceback, no secrets.

    A ValueError is the pipeline talking to the analyst (an unusable topic, sections not
    yet approved), so its message stands alone, as the draft route shows it; so is a
    SearchKeyError (the web-search key is missing or was refused).  Anything else is named
    by its type.  Any configured secret that an error message happens to quote is removed
    before it is recorded.
    """
    if isinstance(exc, (ValueError, SearchKeyError, bedrock_provider.BedrockError, NothingDrafted)):
        text = " ".join(str(exc).split())
    else:
        text = user_message(exc)
        if text == redact(describe(exc)):   # not a connection or database failure: drop the class name, keep the redacted words
            detail = text.removeprefix(f"{type(exc).__name__}:").strip() or "no detail"
            return (f"An unexpected error occurred ({detail}). Try again; if it happens again, report it with the "
                    "section name.")[:600]
    return redact(text)[:600]


def provider_problem() -> Optional[str]:
    """Why a draft cannot run with the configured provider, or None.

    Checked before a draft claims the slot or fetches anything: without it, a draft with no
    credentials would fetch every source first and then fail inside the SDK.
    Local mode is checked the same way for its web-search key: every section but Digital
    Payments searches afresh each draft, and Digital Payments' cache lasts one day.  Only
    a missing key is known here; a key Exa refuses is reported by the search itself.
    """
    provider = configured_provider()
    if not provider:
        return NOT_CONFIGURED
    if provider == "anthropic":
        return ANTHROPIC_REMOVED
    if provider not in PROVIDERS:
        return f"Unknown {PROVIDER_ENV_VAR} value {provider!r}; expected 'bedrock' or 'local'."
    if provider == "bedrock":
        return bedrock_provider.env_problem()
    if provider == "local" and not (os.environ.get(EXA_KEY_ENV_VAR) or "").strip():
        return EXA_KEY_MISSING
    return None



def uses_provider(spec: SectionSpec) -> bool:
    """Whether drafting the section calls the LLM provider (the Executive Summary never does)."""
    return not spec.requires_approved


def report_label(report_type: str, period: str) -> str:
    return period or TYPES[report_type].title


def chosen_report(report_type: str, period: Optional[str], kind: Optional[str]) -> tuple[str, Optional[str]]:
    """The normalized period (422 if it does not fit the type) and the companion kind (422 if unknown)."""
    try:
        normalized = normalize_period(report_type, period)
    except PeriodError as exc:
        raise HTTPException(422, str(exc))
    if report_type == COMPANION and kind is not None and kind not in {k["slug"] for k in companion_kinds()}:
        raise HTTPException(422, f"unknown companion report kind {kind!r}")
    return normalized, kind


def week_of(week_ending: str) -> Week:
    try:
        return Week(date.fromisoformat(week_ending))
    except NotAFriday as exc:
        raise ProblemError(422, str(exc), "week_not_valid")
    except ValueError:
        raise ProblemError(422, f"'{week_ending}' is not a date. Choose the Friday the week ends on.", "week_not_valid")


class Deps:
    """The state one app shares between its routers: the review store, the drafting seats and queue, the run registry, the
    roots the weekly inputs, sources, snips, charts and exports are kept under, and the injected fetchers (create_app builds it)."""

    def __init__(self, db_path, *, draft_stale_after, clock, run_keepalive, inputs_root, fetch_bulletin, export_root,
                 fetch_usd_rates, notable_registry, charts_root, sources_root, fetch_source, search_sources, chat_agent=None,
                 fetch_items=None, read_fund_snip=None, read_mmf_page=None, send_email=None, fi_fetchers=None):
        self.db_path = db_path
        self.draft_stale_after = draft_stale_after
        self.clock = clock
        self.run_keepalive = run_keepalive
        self.fetch_bulletin = fetch_bulletin
        self.export_root = export_root
        self.fetch_usd_rates = fetch_usd_rates
        self.fetch_items = fetch_items
        self.read_fund_snip = read_fund_snip
        self.read_mmf_page = read_mmf_page
        self.fi_fetchers = fi_fetchers   # None: the section's own network fetchers (fixed_income/weekly.py)
        self.charts_root = charts_root
        self.fetch_source = fetch_source
        self.search_sources = search_sources
        self.send_email = send_email
        self.write_lock = threading.Lock()
        self.draft_slot = DraftSlot(capacity=draft_concurrency(), stale_after=draft_stale_after, clock=clock)
        self.run_store = RunStore(db_path)
        self.runs = RunRegistry(store=self.run_store)  # live runs stream from memory; every change is also written through (api/runs.py)
        self.queue_max = draft_queue_max()
        self.waiting: deque[tuple[Run, SectionSpec, DraftContext]] = deque()   # runs waiting for a seat, first in first out
        self.seats = threading.Lock()   # "take a seat or join the queue" and "free a seat, start the next" are each one step
        self.root = Path(inputs_root) if inputs_root is not None else None
        self.sources_dir = Path(sources_root) if sources_root is not None else None
        self.snips_dir = Path(sources_root).parent / "snips" if sources_root is not None else None
        self.detectors = notable.REGISTRY if notable_registry is None else notable_registry
        self.gather_stamps: dict[tuple[str, str], float] = {}   # (Friday, piece) -> when it was last looked for, in memory only
        self.gather_cooldown = 3600.0
        self.chat = Chat(self, chat_agent)   # the analyst chat's seats and worker, apart from the drafting seats above

    def load(self, run_id: int) -> CoordinatorReview:
        try:
            return review_store.load_review(run_id, db_path=self.db_path)
        except KeyError:
            raise ProblemError(404, f"There is no saved review number {run_id}. Go back to the overview and open the section again.", "review_not_found")

    def save(self, review: CoordinatorReview) -> None:
        new = review.run_id is None
        try:
            review_store.save_review(review, section=section_slug(review), db_path=self.db_path)
        except review_store.ReviewAlreadyDecided as exc:
            raise ProblemError(409, str(exc), "review_already_decided")
        except LookupError as exc:
            raise HTTPException(404, str(exc))
        if new:
            chart_store.persist(review, self.charts_root)   # a new review's chart files, under the run id it was just given

    def mutate(self, run_id: int, change) -> dict:
        """Load, refuse if already decided, apply ``change(review)``, save, return the review."""
        with self.write_lock:
            review = self.load(run_id)
            if review.decision is not None:
                raise ProblemError(409, f"This section was already {review.decision} (review {run_id}), so it cannot be changed. "
                                         "Reload the page to see the decision.", "review_already_decided")
            change(review)
            self.save(review)
            return serialize_review(review)

    def stamp(self, review: CoordinatorReview, report_type: str, period: str) -> CoordinatorReview:
        """Set the review's key before its first save (a weekly build knows nothing of report types)."""
        review.report_type, review.period = report_type, period
        return review

    def build_tracked(self, spec: Any, ctx: Any, report_type: str, period: str) -> CoordinatorReview:
        """The section's build, with the draft's Bedrock calls and tokens counted (and capped) as one, and saved as ``usage``."""
        with bedrock_provider.track_usage() as used:
            review = self.stamp(spec.build(ctx), report_type, period)
        if used.calls:
            review.section["usage"] = bedrock_provider.usage_record(used, bedrock_provider.model_id())
        return review

    def run_quick(self, build: Callable[[], CoordinatorReview]) -> dict:
        """A section that neither searches nor calls the LLM (the Executive Summary).

        It takes no draft slot: it finishes at once and spends nothing, so a long draft of
        another section must not hold it up.
        """
        review = build()
        with self.write_lock:
            self.save(review)
        return serialize_review(review)

    def run_draft(self, slug: str, build: Callable[[], CoordinatorReview], report_type: str = WEEKLY,
                  period: str = "") -> dict:
        """Take a drafting seat, run ``build``, save the result at once, and free the seat.

        A fresh draft is saved before it is returned, so a closed tab never loses a paid run.
        The one exception is a run that held the slot so long it was taken over as stuck: its
        result is discarded (see api/draft_slot.py), because saving it would put an abandoned
        run over the newer draft that replaced it.
        """
        claim = self.claim_slot(slug, report_type, period)
        try:
            review = build()
        except BaseException:
            self.free_seat(claim)
            raise
        if not self.free_seat(claim):
            log.warning("draft of %s finished after it was replaced as stuck; its result was discarded", slug)
            raise ProblemError(409, DISCARDED_AS_STUCK, "draft_discarded")
        with self.write_lock:
            self.save(review)
        return serialize_review(review)

    def take_seat(self, slug: str, report_type: str, period: str) -> Claim:
        """Take a drafting seat or raise DraftBusy; a seat held past the stale limit is taken over."""
        title = spec_for(report_type, slug).title
        if report_type != WEEKLY or period:
            title = f"{title} ({report_label(report_type, period)})"
        claim, replaced = self.draft_slot.claim(slug, title, report_type, period)
        if replaced is not None:
            log.warning("draft of %s (started %.0fs ago) was treated as stuck and replaced by a draft of %s",
                        replaced.slug, claim.started_at - replaced.started_at, slug)
        return claim

    def claim_slot(self, slug: str, report_type: str, period: str) -> Claim:
        """The synchronous draft routes: refuse a draft the provider cannot run (409), then take a seat (409 if all are taken;
        only a run, started with POST /api/runs, waits in the queue)."""
        problem = provider_problem()
        if problem:
            raise ProblemError(409, problem, "drafting_off")
        try:
            return self.take_seat(slug, report_type, period)
        except DraftBusy as exc:
            raise ProblemError(409, busy_message(exc), "draft_busy")

    def free_seat(self, claim: Claim) -> bool:
        """Give a seat back and start the next queued run.  False means the seat had been taken over as stale."""
        released = self.draft_slot.release(claim)
        self.start_next()
        return released

    def start_next(self) -> None:
        """A seat is free: start queued runs, oldest first, while seats last."""
        while True:
            with self.seats:
                if not self.waiting:
                    return
                run, spec, ctx = self.waiting[0]
                try:
                    claim = self.take_seat(spec.slug, ctx.report_type, ctx.period)
                except DraftBusy:
                    return
                self.waiting.popleft()
                run.begin(self.clock())
            self.launch(run, spec, ctx, claim)

    def launch(self, run: Run, spec: SectionSpec, ctx: DraftContext, claim: Optional[Claim]) -> None:
        threading.Thread(target=self.guarded_run, args=(run, spec, ctx, claim), name=f"run-{run.run_id[:8]}", daemon=True).start()

    def guarded_run(self, run: Run, spec: SectionSpec, ctx: DraftContext, claim: Optional[Claim]) -> None:
        """One run's thread: whatever happens in it ends this run only, and its seat always goes back."""
        try:
            self.work_run(run, spec, ctx, claim)
        except Exception as exc:  # noqa: BLE001 - work_run reports the failures it foresees; this is the rest
            log.warning("run %s (%s) stopped unexpectedly: %s", run.run_id, spec.slug, safe_describe(exc))
            if run.status in ACTIVE:
                run.fail("The draft stopped unexpectedly. See the server log.")
                self._fail_auto_run(run)
        finally:
            if claim is not None:
                self.free_seat(claim)   # a no-op when work_run already gave the seat back (before it saved)

    def enqueue_run(
        self,
        body: RunRequest,
        *,
        is_auto: bool = False,
        on_registered: Optional[Callable[[Run], None]] = None,
    ) -> tuple[Run, Optional[int]]:
        """Validate, register, and launch or queue one draft run.  Shared by POST /api/runs and the auto-draft scheduler."""
        from api.runs import QUEUED

        spec, ctx, report_type, period = self.resolve_draft(body.section, body)
        if body.provider is not None and body.provider.strip().lower() != provider_label():
            raise ProblemError(
                409,
                "The tool's drafting mode changed after this page was opened. Reload the page to see what a draft "
                "will use, then start it again.",
                "draft_mode_changed")
        needs_seat = uses_provider(spec)
        if needs_seat:
            problem = provider_problem()
            if problem:
                raise ProblemError(409, problem, "drafting_off")
        try:   # the sources this draft reads, so a change to another section's sources is not held up by it
            piece_keys = frozenset((source_store.subject_key(p.subject), latest_friday(p.end).isoformat()) for p in
                                   (pieces_for(report_type, period, spec.slug, sections=ctx.sections, today=date.today()) or [])) \
                if needs_seat else frozenset()
        except Exception:  # noqa: BLE001 - a piece list that cannot be built only means no source is held back
            piece_keys = frozenset()
        with self.seats:
            try:
                run = self.runs.start(report_type, period, spec.slug, spec.title, TYPES[report_type].title, self.clock(),
                                      status=QUEUED if needs_seat else RUNNING)
            except RunAlreadyRunning:
                raise ProblemError(
                    409,
                    f"{spec.title}{f' for {period}' if period else ''} is already being drafted or is queued. It is saved when "
                    "it finishes, and the overview shows it until then. Wait for it, then open it from the overview.",
                    "draft_already_running")
            run.is_auto = is_auto
            run.piece_keys = piece_keys
            claim: Optional[Claim] = None
            if needs_seat:
                if not self.waiting:   # nobody is ahead of this run
                    try:
                        claim = self.take_seat(spec.slug, report_type, period)
                    except DraftBusy:
                        pass
                if claim is None:
                    if len(self.waiting) >= self.queue_max:
                        self.runs.discard(run)
                        raise HTTPException(429, f"The draft queue is full ({self.queue_max} waiting). Try again when one of the "
                                                 "drafts has finished.")
                    self.waiting.append((run, spec, ctx))
                else:
                    run.begin(self.clock())
            position = next((i + 1 for i, (r, _, _) in enumerate(self.waiting) if r is run), None)
        if on_registered is not None:
            on_registered(run)
        if claim is not None or not needs_seat:
            self.launch(run, spec, ctx, claim)
        return run, position

    def _cost_alert(self, run: Run) -> None:
        """Email the admins when this run cost more than the alert multiple times the first runs' average."""
        try:
            alert = run_cost.alert_for(self.db_path, run.run_id)
            if alert is not None:
                notify_cost_alert(self.db_path, alert=alert, section_title=run.section_title, send_email=self.send_email)
        except Exception as exc:  # noqa: BLE001 - a cost alert never breaks a finished draft
            log.warning("cost alert failed for %s: %s", run.run_id, type(exc).__name__)

    def _finish_auto_run(self, run: Run, review: CoordinatorReview, is_dev: bool) -> None:
        """If ``run`` belongs to an auto-draft, record completion and notify the assigned analyst once."""
        if not run.is_auto:
            return
        try:
            row = auto_store.get_auto_run_by_run_id(run.run_id, self.db_path)
            if row is None:
                return
            if auto_store.claim_notification(row["report_type"], row["period"], row["section"], run.run_id, self.db_path):
                notify_section_finished(
                    self.db_path,
                    section_slug=run.section,
                    section_title=run.section_title,
                    period=run.period,
                    review=review,
                    is_dev=is_dev,
                    send_email=self.send_email,
                )
            auto_store.upsert_auto_run(
                row["report_type"],
                row["period"],
                row["section"],
                status="finished",
                run_id=run.run_id,
                review_id=review.run_id,
                last_error=None,
                next_retry_at=None,
                db_path=self.db_path,
            )
        except Exception as exc:  # noqa: BLE001 - notification failure never breaks a finished draft
            log.warning("auto-draft finish hook failed for %s: %s", run.run_id, type(exc).__name__)

    def _fail_auto_run(self, run: Run) -> None:
        """If ``run`` belongs to an auto-draft, schedule a retry or notify on final failure."""
        if not run.is_auto:
            return
        try:
            row = auto_store.get_auto_run_by_run_id(run.run_id, self.db_path)
            if row is None:
                return
            try:
                max_retries = max(1, min(10, int(os.environ.get("CYTONN_AUTO_MAX_RETRIES") or 3)))
            except ValueError:
                max_retries = 3
            try:
                retry_mins = max(1, min(180, int(os.environ.get("CYTONN_AUTO_RETRY_MINUTES") or 15)))
            except ValueError:
                retry_mins = 15
            error_text = (run.events[-1].detail if run.events else None) or "Draft failed"
            attempts = int(row["attempts"])
            next_retry = None
            if attempts < max_retries:
                now_utc = datetime.fromtimestamp(self.clock(), tz=timezone.utc)
                next_retry = (now_utc + timedelta(minutes=retry_mins)).isoformat(timespec="seconds")
            if attempts >= max_retries and auto_store.claim_notification(
                row["report_type"], row["period"], row["section"], run.run_id, self.db_path
            ):
                notify_section_failed(
                    self.db_path,
                    section_slug=run.section,
                    section_title=run.section_title,
                    period=run.period,
                    error_message=error_text,
                    attempts=attempts,
                    send_email=self.send_email,
                )
            auto_store.upsert_auto_run(
                row["report_type"],
                row["period"],
                row["section"],
                status="failed",
                run_id=run.run_id,
                last_error=error_text,
                next_retry_at=next_retry,
                db_path=self.db_path,
            )
        except Exception as exc:  # noqa: BLE001 - never crash worker thread
            log.warning("auto-draft failure hook failed for %s: %s", run.run_id, type(exc).__name__)

    def queue_position(self, run: Run) -> Optional[int]:
        """1 for the run next in line, or None when it is not waiting."""
        with self.seats:
            return next((i + 1 for i, (r, _, _) in enumerate(self.waiting) if r is run), None)

    def resolve_draft(self, slug: str, body: DraftRequest) -> tuple[SectionSpec, DraftContext, str, str]:
        """Validate one draft request: (the section's spec, its draft context, the report type, the normalized period).

        Both ways of starting a draft (the synchronous route and a run) go through this, so
        they refuse the same things with the same words: a period that does not fit the type
        (422), an unknown section (404), an unavailable one (409), a missing topic (422).
        """
        report_type = body.report_type
        period, kind = chosen_report(report_type, body.period, body.kind)
        spec = spec_for(report_type, slug, kind)
        if spec is None:
            raise HTTPException(404, f"no section {slug!r} in the {TYPES[report_type].title}")
        if not spec.available or spec.build is None:
            raise ProblemError(409, f"{spec.title} cannot be drafted yet. {spec.reason}", "draft_section_unavailable")
        topic = body.topic or None
        if spec.needs_topic and not (topic and topic.strip()):
            raise ProblemError(422, f"Type a topic for {spec.title} first, then start the draft.", "draft_topic_missing")
        if topic and topic.strip():
            try:
                topic = clean_topic(topic)  # whitespace-normalized; over focus.review_run.MAX_TOPIC_CHARS is refused
            except ValueError as exc:
                raise ProblemError(422, str(exc), "draft_topic_invalid")
        titles: tuple[str, ...] = ()
        if spec.needs_topic and body.sections and body.sections.strip():
            try:
                titles = tuple(clean_sections(body.sections))   # over MAX_SECTIONS or MAX_SECTION_TITLE is refused, never cut
            except ValueError as exc:
                raise ProblemError(422, str(exc), "draft_input_invalid")
        if spec.needs_topic and not titles and configured_provider() == "bedrock":
            raise ProblemError(409, SECTIONS_REQUIRED, "draft_sections_required")
        ctx = DraftContext(report_type=report_type, period=period, topic=topic, sections=titles, db_path=self.db_path,
                           week_ending=week_ending_of(period) if report_type == WEEKLY else None, inputs_root=self.root)
        return spec, ctx, report_type, period

    def find_run(self, run_id: str) -> Run:
        run = self.runs.get(run_id)
        if run is None:
            raise ProblemError(404, "This draft run is no longer known: the tool was restarted, and runs are not kept "
                                     "across a restart. Any draft that finished is saved; go back to the overview to find it.", "run_unknown")
        return run

    def work_run(self, run: Run, spec: SectionSpec, ctx: DraftContext, claim: Optional[Claim]) -> None:
        """The worker thread of one run: the draft route's build, release and save, reported to the run.

        Same builder, same stamp, same save as the draft route, so the review it leaves is the
        same review.  The run is finished only once that review is saved; every other way out
        is ``run_failed`` with the reason.
        """
        run.record(RUN_STARTED, spec.title)
        current_observer.set(run.record)   # this thread's draft: a provider that waits and retries reports it here
        if claim is not None and configured_provider() == "bedrock":
            self.gather_for(spec, ctx, run.record)   # never raises: a draft goes ahead with whatever sources are saved
            self.autofetch_for(spec, ctx, run.record)   # never raises: a table that cannot be fetched is left to the analyst
        try:
            review = self.build_tracked(spec, replace(ctx, on_event=run.record), ctx.report_type, ctx.period)
        except BaseException as exc:
            if claim is not None:
                self.free_seat(claim)
            if isinstance(exc, Exception):   # logged first: once the run says "failed" a reader may look for the line at once
                log.warning("run %s (%s) failed: %s; %s", run.run_id, spec.slug, safe_describe(exc), frames(exc))
            run.fail(failure_message(exc))
            self._fail_auto_run(run)
            if not isinstance(exc, Exception):
                raise
            return
        if claim is not None and not self.free_seat(claim):   # the seat goes back before the save, so the next run starts at once
            log.warning("draft of %s finished after it was replaced as stuck; its result was discarded", spec.slug)
            run.fail(DISCARDED_AS_STUCK)
            self._fail_auto_run(run)
            return
        try:
            with self.write_lock:
                review_store.save_review(review, section=section_slug(review), db_path=self.db_path)
                chart_store.persist(review, self.charts_root)
            if review.section.get("usage"):
                run.record_usage(review.section["usage"])
                self._cost_alert(run)
            dev = is_dev_draft(review)
            self.chat.run_finished(run.key, review.run_id, dev)   # before the run ends, so whoever sees it finished sees the card
            run.finish(review.run_id, review_counts(review), dev, DEV_MODE_LABEL if dev else None)
            self._finish_auto_run(run, review, dev)
        except Exception as exc:  # noqa: BLE001 - the run must end, and say why
            # no traceback for a database error: its message can name the host and the user
            log.warning("run %s (%s) could not save its review: %s", run.run_id, spec.slug, safe_describe(exc),
                        exc_info=not database.is_postgres_error(exc))
            run.fail(failure_message(exc))
            self._fail_auto_run(run)

    def refuse_while_drafting(self, subject: str, friday: str) -> None:
        """A draft reads the saved sources of its own pieces as it goes, so none of those may change under it.  Refuses only
        while a draft that reads this piece (``subject`` filed under ``friday``) is running or queued; a draft of any other
        section is no reason to wait.  A running draft past the stale limit is treated as stuck and does not hold anything."""
        key = (source_store.subject_key(subject), friday)
        for run in self.runs.active():
            if run.status == RUNNING and self.clock() - run.started_at >= self.draft_stale_after:
                continue
            if key in run.piece_keys:
                raise HTTPException(409, f"{run.section_title} is being drafted or is queued, and it reads this piece's sources, so "
                                         "they cannot be added or removed until it finishes. Wait for it, then try again.")

    def autofetch_for(self, spec: SectionSpec, ctx: DraftContext, on_event: Callable[..., object]) -> None:
        """The CBK form tables of the weekly Fixed Income draft (interbank rates, remittances, Eurobond openings) are fetched
        here, when the draft starts, so the analyst does not fetch them by hand.  A table someone typed or confirmed is never
        replaced; one that cannot be fetched (CBK has not published it, or cannot be reached) is left as it is and the draft
        says so, as the draft does for any table the form lacks.  Never raises."""
        if spec.slug != "fixed_income" or ctx.report_type != WEEKLY or not ctx.week_ending or self.fetch_items is None:
            return
        try:
            week = Week(ctx.week_ending)
            form = weekly_analyst.read_form(week, self.root)
        except Exception as exc:  # noqa: BLE001 - fetching never fails a draft
            log.warning("fetching the CBK tables was skipped: %s", type(exc).__name__)
            return
        for key in FETCHERS:
            label = weekly_analyst.TABLES[key].label
            held = key in form["tables"]
            if held and key not in form["unconfirmed"] and form["carried"].get(key, {}).get("from") != weekly_analyst.FETCHED:
                continue   # typed, or confirmed: the analyst's own
            on_event(SOURCE_STARTED, label)
            try:
                rows, note = self.fetch_items(key, week)
                with self.write_lock:
                    weekly_analyst.fetched(week, key, rows, note, self.root, self.db_path)
                history_weekly.record_fetch(week, key, rows, note, self.db_path)
                on_event(SOURCE_FINISHED, label)
            except Exception as exc:  # noqa: BLE001 - one table failing leaves the others to be fetched
                log.warning("fetching %s for %s was skipped: %s", key, ctx.week_ending, safe_describe(exc))
                on_event(SOURCE_FAILED, label, detail=f"not fetched: {failure_message(exc)}")

    def gather_for(self, spec: SectionSpec, ctx: DraftContext, on_event: Callable[..., object]) -> None:
        """The gather step at the start of a Bedrock run: search for the sources of each piece of the section."""
        if spec.slug == "real_estate" and ctx.report_type == WEEKLY:
            return   # the weekly Real Estate is written from the analyst's snips alone: nothing is searched for it
        try:
            pieces = pieces_for(ctx.report_type, ctx.period, spec.slug, sections=ctx.sections, today=date.today()) or []
            _, looked = source_gather.gather(pieces, search=self.search_sources, fetch=self.fetch_source, root=self.sources_dir, on_event=on_event,
                                            limits=source_gather.limits_from_env(spec.slug))
            for p in pieces if looked else []:
                self.gather_stamps[(latest_friday(p.end).isoformat(), source_store.subject_key(p.subject))] = self.clock()
        except Exception as exc:  # noqa: BLE001 - gathering never fails a draft
            log.warning("gathering sources for %s was skipped: %s", spec.slug, type(exc).__name__)
