# Sources step audit (read-only, 2026-11-26)

Scope: what exists today for finding sources per weekly section, before designing a "qualifies this week" summary. Read from the code on `main` (1e6558f) plus the working tree. Nothing was changed or run. No figures, confidential data or article text are quoted.

Two names in the brief do not exist in the code: there is **no `RESULTS_LAG` constant, no 122-day results window, and no `same_event` dedupe** anywhere in the repository (searched `backend/`, `frontend/src`, `e2e/`, `documentation/`, `tmp/`). Where the brief assumes them, this audit says what exists instead.

## The shared pipeline (same for every section)

| Part | Where | What it does |
| --- | --- | --- |
| Pieces | `source_pieces.pieces_for()` | Turns a section into a list of `Piece` (subject, window, preferred domains, market flag, site, max pages). The subject is a brief's label or a company name. This is the only "topic" concept. |
| Query | `common/gather.gather_piece()` | One query string per piece: `"<label> Kenya"` (market name from `CYTONN_SOURCES_MARKET`), or the label alone when `Piece.market` is False (Digital Payments, Real Estate, equities companies). No synonyms, no per-piece query text. |
| Search | `common/gather.exa_search()` -> `drafting/local.LocalProvider._exa_search()` | Exa `/search`, `numResults` 5 (`NUM_RESULTS`), `startPublishedDate` = window start, no end date sent, text capped at 3,000 characters (`prompts.CONTEXT_CHARS_PER_RESULT`). Cached per query, domains, window start and today in `data/exa_cache/gather_<hash>.json`. |
| Passes | `gather_piece()` | Pass 1 on the brief's `preferred_domains`. Pass 2 on the other hosts `source_policy.search_hosts()` allows, only if pass 1 gave fewer than `enough` (3) usable results. At most 2 queries per piece. |
| Usable | `gather._usable()` | Keeps a result with a URL, a host, a search-supplied date inside the window, not social, not an exact URL already seen in this pool, not an exact URL already saved for the piece, not an exact URL in `dismissed.json`, and (if set) a host the policy allows. Newest first, first 4 kept (`max_pages`). |
| Save | `gather._save()` -> `sources.fetch_page()` | Fetches the page with every network safety rule; the page's own date (meta or `time` tag) is preferred, the search date is the fallback, a page dated outside the window raises `OutOfWindow` and is dropped with a `source_left_out` event. If the fetch fails for any other reason, the Exa text is saved instead via `from_paste` with the flag "Text supplied by the search service". |
| Store | `common/sources.py` | `<data>/inputs/sources/<Friday>/<id>.txt` (+ raw `.html`/`.pdf`), `manifest.json`, `looks.json` (per piece: `looked_at`, `found`, `searched`, route, note), `dismissed.json` (piece + URL of removed found sources). |
| Draft use | `drafting/bedrock.py` | `sources_for()` reads saved sources only; `within_window()` drops out-of-window ones (and undated ones for `dated_only` briefs); `by_policy()` drops a found source whose host the policy no longer allows. Each source is cut to 12,000 characters in the prompt. The model decides relevance ("What qualifies: ..." from `NarrativeBrief.focus`) and each claim's quote is checked word for word by `review/checks.check_sourced_claim`. |

**Relevance is decided only by the model at draft time.** Nothing between search and save checks that a page is about the piece's topic.

## Per section

### Fixed Income

1. **Groups.** Three briefs in `fixed_income/weekly.py` (`BRIEFS`, around line 126): "Monetary policy and inflation" (domains centralbank.go.ke, knbs.or.ke, epra.go.ke), "Government borrowing and fiscal policy" (treasury.go.ke, parliament.go.ke, imf.org), "Fixed income markets" (centralbank.go.ke, nse.co.ke, cma.or.ke). All three are `dated_only=True` and carry `IN_THE_WEEK` (the event itself must be in the week). Query: label + " Kenya". Pass 2 hosts from `equities/source_policy.json` section `fixed_income.named` (CBK, KNBS, EPRA, Treasury, Parliament, IMF, NSE, CMA), news list empty.
2. **Candidates and rules.** No candidate list (topics, not entities). Window: the six days up to the Friday (`Piece.window`). The tables (auctions, bulletin, net borrowing) come from readers, not from the Sources step.
3. **Accept or reject.** Shared pipeline only. Each brief's `focus` sentence is shown to the model, not applied at gather.
4. See the shared section below.
5. **Missing for a summary.** "Who qualifies" is "which events happened": there is no list to tick against, so the summary would be "N pages found per topic" plus a model or rule judgement. Needs a per-topic relevance rule (see section 3 below).

### Equities

1. **Groups.** Briefs in `equities/review_run.py` (`BRIEFS`, line 36 on): "Listed company earnings and dividends" (nse.co.ke), "Corporate actions and deals", "Capital markets regulation" (cma.or.ke, nse.co.ke), plus a banking brief; all `dated_only` with `IN_THE_WEEK`. Then one piece per company from `equities/companies.pieces()`.
2. **Candidates.** `equities/companies.json`: 15 companies (11 banks, 4 insurers; name, type, domain, optional `ir`, `start`, `scope`, `hosts`, `kenya_only`). The list is documented in `equities/CLAUDE.md` ("Listed banks and insurers", 2026-11-12); who chose the 15 is not recorded there. **Qualifying rule:** none beyond "has a page dated inside the report week" (`common/site_read.py`: links dated outside the week dropped, undated pages fetched and dated, refused outside the week). There is **no results window and no `RESULTS_LAG`**: a company that published results three weeks ago does not qualify this week. The earnings brief may read every company site (`company_sites` in `source_policy.json`, 2026-11-17).
3. **Accept or reject.** Company pieces: `Company.owns()` (host, subdomain, `scope` path, country-code filter), robots.txt, up to 3 start pages, `MAX_ATTEMPTS` 6 page fetches, `PAGES_PER_COMPANY` 2 saved; Exa search on the company domain only when the site read gave nothing (`only_domains`). Dedupe across parts happens after drafting: a company whose claims cite only pages already cited by a highlight is shown once ("same address, not same event", `equities/CLAUDE.md`).
4. Gather budget for this section is 420 s (`gather.SECTION_SECONDS`).
5. **Missing.** The candidate list exists and `looks.json` already records a per-company route and note ("website not set", "no news or results page dated in the week"), and `company_notes` prints "Not searched" and "Nothing this week". This is the closest thing to a "qualifies / left out and why" list in the repo. Missing: a results window rule (if the team wants one), a reporting calendar, and a "qualifies but no source" state distinct from "nothing this week".

### Real Estate (weekly)

1. **Groups.** The weekly does **not search at all**: `deps.gather_for()` returns early for weekly Real Estate, and `/api/sources` and `/gather` refuse it. Sources are the analyst's confirmed snips per sector (`real_estate/snips.SECTORS`: Industry reports, Residential sector, Land, Hospitality and Tourism, Mixed-use developments, Infrastructure). The searched briefs in `real_estate/review_run.py` (Residential and mortgage lending, Affordable housing, Hospitality and tourism, Infrastructure, Commercial, Land) serve the Markets Reviews only.
2. **Candidates.** Three REITs from the Ibuka PDF (a reader, not a search). No other list.
3. **Accept or reject.** Snip confirmation by the analyst; snips skip the date window; `snips.problems()` names unconfirmed and misfiled snips.
5. **Missing.** An automatic search would reverse a team decision ("Only the analyst's snips feed the weekly's sectors"). The only fit is a per-sector "snip missing" state, which `unavailable` blocks with `sector` already give at draft time.

### Digital Payments

1. **Groups.** One piece per company in `digital_payments/highlights.HIGHLIGHT_COMPANIES`: Visa, Mastercard, American Express, PayPal, Circle, each with its IR domain. Query: company name alone (`market=False`). Policy allows only that company's IR host (`source_policy.json` `digital_payments.pieces`), so there is no pass 2.
2. **Candidates and rule.** Priority rule (team, 5 Nov 2026, recorded in `backend/src/cytonn_weekly/CLAUDE.md`): the first four (`N_PRIORITY`) are always searched, the remaining slot(s) up to 4 filled from the others; Block and Global Payments are never highlighted. Window: `_week_window(today)`, the six days up to the Friday. **There are no earnings reporting dates in the code**: a company "qualifies" only if an IR page dated in the week exists. A quarter-end results calendar is not modelled.
3. **Accept or reject.** Shared pipeline, single host per piece.
5. **Missing.** A reporting calendar (expected results date per company per quarter) to turn "no page found" into "expected to report, no source found, please paste". The priority rule already exists.

### Focus of the Week

1. **Groups.** One piece per typed section title (`focus/review_run.py`, closing title excluded). Query: title + " Kenya". Pass 2 hosts from `source_policy.json` `focus.named`.
2. **Candidates.** None: topics are typed by the analyst each week. With Bedrock, no typed titles means the draft is refused.
3. **Accept or reject.** Shared pipeline; findings only, no prose.
5. **Missing.** "Qualifies this week" does not apply; a pre-run is possible only after the analyst types the titles, so no unattended run can happen before the page is opened.

## 3. Why the two reported cases happened

**Two saved sources with the same fingerprint (a82673a1).** The fingerprint on screen is the first 8 characters of `sha256`, the content hash (`frontend/src/lib/sources.ts`, `hashPrefix(s.sha256)`). The saved **id** is a different hash, of subject, URL and content (`sources._id`). `_save` treats two sources as one only when the id matches. So identical content saved under a different URL string, or under a different piece, gives two ids and one fingerprint. The 3,000-character size is exactly Exa's text cap, which says both were saved by the fallback (`TEXT_FROM_SEARCH`, `from_paste` of Exa's text) after `fetch_page` could not read the page; the fallback hashes the text, so two results with the same Exa text hash alike. The gather's own dedupe is exact URL only (`_usable`'s `seen`, the saved-URL `skip` set, `dismissed.json`): a trailing slash, a query string, a case difference, or an alternate path to the same CMA document all pass. The CMA host is allowed for both "Fixed income markets" and "Capital markets regulation", so the same page under both pieces is also possible. There is no content-hash dedupe within a piece or a week.

**An unrelated page under "Government borrowing and fiscal policy".** Nothing checks topic before saving. Pass 1 searches Exa restricted to treasury.go.ke, parliament.go.ke and imf.org with the query "Government borrowing and fiscal policy Kenya"; Exa returns its five nearest matches on those hosts, and on government hosts with few pages in a six-day window the nearest can be any dated notice (a parliamentary or county item on parliament.go.ke, a Treasury regulations notice). `_usable` keeps every result that has a date inside the window and an allowed host, so all are saved. The model is told what qualifies at draft time and should decline them, but they still sit in the panel and count toward `enough` (3), which also stops a later search from looking for better pages.

## 4. Triggers, cost, storage, use

- **Triggers.** (a) Start of every run (`POST /api/runs`) with `CYTONN_LLM_PROVIDER=bedrock`, inside `deps.work_run()` **after a drafting seat is taken**, before the build. The synchronous draft route does not gather. (b) "Search for sources" / "Look again" on one piece (`api/routers/sources.py`, `POST /api/sources/gather`), once an hour per piece in memory (`gather_cooldown` 3600 s; reset after a removal; lost on restart). No scheduled run exists; APScheduler is installed and unused.
- **Search credits.** At most 2 Exa calls per piece; a piece with 3 or more saved sources makes none; the same query on the same day is served from cache. Weekly worst case: Fixed Income 6, Equities about 4 briefs x 2 + 15 companies x 1 (only when the site gave nothing) = up to about 23, Digital Payments 5 (one pass each), Focus up to 16 (8 titles x 2), Real Estate 0.
- **Model credits.** The gather makes no model call. The draft then calls Bedrock once per piece with sources (capped at 60 calls per draft, `CYTONN_BEDROCK_MAX_CALLS_PER_DRAFT`).
- **Time.** Gather cap 150 s per run, 420 s for Equities; one Exa call waits up to 20 s, one page fetch up to 20 s; company sites at 4 in parallel, 0.5 s between requests per site. Not measured live.
- **Stored.** Per source: id, subject, week_end, url (final URL after same-host redirects), host, title, published_date, fetched_at (UTC), origin (`found`, `fetched`, `pasted`, `snip`), sha256, text_sha256, chars, flags. Per piece: the last look. Per removal of a found source: piece + URL. There is no separate "found automatically at" field: `fetched_at` with `origin: found` serves.
- **Use.** Saved sources are the only input to the Bedrock narrative; see the table above.

## 5. What a "qualifies this week" summary needs

| Need | Fixed Income | Equities | Real Estate | Digital Payments | Focus |
| --- | --- | --- | --- | --- | --- |
| Candidate list | none (topics) | exists, `companies.json` (15) | REITs only, from a reader | exists, `HIGHLIGHT_COMPANIES` (5) | none (typed) |
| Qualifying rule | "event in the week", model-judged only | "page dated in the week"; no results window | n/a (snips) | "IR page dated in the week" + priority rule; no reporting calendar | n/a |
| "Qualifies, no source" state | no basis without a calendar | partly: `looks.json` route and note, `company_notes` | per-sector unavailable block | needs a reporting calendar | n/a |
| Left-out list and why | events exist (`source_left_out`) but are not kept after the run | same, plus `company_notes` | `snips.problems()` | same as FI | same as FI |
| Stored "removed on purpose" | exists: `dismissed.json`, by exact URL, found sources only | same | n/a | same | same |
| Pre-open scheduled hook | none | none | none | none | impossible before titles are typed |

**Same across sections:** the store, the looks record, `dismissed.json`, the gather entry point (`gather(pieces, ...)` can be called without a run), the lack of a topic filter, URL-only dedupe, the lack of a persisted left-out list. A scheduled hook would be one caller of `gather()` per section, outside the seat. **Different:** whether a candidate list exists (Equities, DP), whether a calendar rule is needed (DP, maybe Equities), and whether searching is allowed at all (weekly Real Estate no, Focus only after titles).

Gaps to close for the design, in order: (1) content-hash dedupe in `sources._save` per week and piece, and URL normalisation in `_usable` and `dismissed`; (2) keep `source_left_out` reasons in `looks.json` so the collapsed list survives the run; (3) a per-piece relevance check before save, or not counting unchecked pages toward `enough`; (4) a candidate and expected-date table for DP (and Equities if wanted); (5) a dismissal keyed by content hash as well as URL.

## 6. Running it unattended on the 2 GB server

- **Gather holds a drafting seat** today (it runs inside `work_run`). A scheduled pre-run must call `gather()` directly, not start a run, or it blocks analysts for up to 420 s per section.
- **Memory.** Each fetch may hold up to 5 MB (`MAX_BYTES`), pdfplumber on a PDF can use far more than its file size, and company sites read 4 at once. Five sections back to back are fine; in parallel, or alongside the NSE OCR (RapidOCR, about a minute) or a draft, they could exhaust 2 GB. Run sections one after another, never with OCR.
- **No global spend cap on Exa.** Limits are per piece and per run; a schedule that fires repeatedly (or a restart that loses the in-memory cooldown) can repeat searches. The cache key includes today, so same-day repeats are free; a second day is not.
- **Unattended writes** go to the Friday folder under the data directory; the Docker container's write access to that bind mount is noted as not yet proven (root CLAUDE.md, Docker).
- **No authentication**, so the schedule must be in-process or a local script, never an exposed route.
- **robots.txt and pacing** exist only for company sites (`site_read.py`); `fetch_page` from search results has no per-host pacing. Fine at a few pages per run, not if the schedule widens.
- **Never-read hosts** stay refused in `fetch_page`, so an unattended run cannot reach them.

## Decisions to confirm with the team, one per section

1. **Fixed Income:** should a found page be checked against its topic before it is saved (a rule per topic, or a cheap model check that spends Bedrock calls), or stay saved and left to the draft's model?
2. **Equities:** does a bank or insurer qualify only with a page dated in the report week (today's rule), or for a set period after its results, and how long? The 122-day `RESULTS_LAG` named in the brief does not exist in the code.
3. **Real Estate:** confirm the weekly stays snip-only, so the summary shows only "sector has no confirmed snip", with no automatic search.
4. **Digital Payments:** who supplies each company's expected results dates each quarter (typed, or read from the IR calendar), so "should have reported, no source found" can be shown?
5. **Focus of the Week:** since titles are typed when the page is opened, should Focus be left out of the scheduled pre-run altogether?
