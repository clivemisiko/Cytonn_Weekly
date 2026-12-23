# Cytonn Weekly Assistant

A chat app that drafts one weekly section at a time. It is separate from the main tool: it has its own page, its own server and its own data folder, and it imports the same engine (`backend/src/cytonn_weekly`) for every fetch, check, draft and Word file. Nothing in the main tool imports it.

## Run it

From the repo root, with the engine installed once (`cd backend; pip install -e .`):

```powershell
cd agentic
python -m uvicorn server:app --port 8010
```

Open http://127.0.0.1:8010. It reads the repo's `.env` for the model:

| `.env` | What drafts the written parts |
| --- | --- |
| `CYTONN_LLM_PROVIDER=local` | Ollama with Phi-4 mini (`ollama pull phi4-mini`); needs `EXA_API_KEY`. Every draft is marked DEV MODE. |
| `CYTONN_LLM_PROVIDER=bedrock` | Claude on Amazon Bedrock; needs the AWS settings in `.env.example`. |

Tables, computed paragraphs and the exact-match checks need no model, so most of Fixed Income and Equities is the same either way. Reading Real Estate snips needs Bedrock.

## What it keeps apart

- Data lives in `agentic/data/` (gitignored): uploads, its own SQLite file `agentic.db`, charts and Word files. Set `CYTONN_DATA_DIR` to point it elsewhere.
- It never uses the hosted database: it blanks `CYTONN_DATABASE_URL` for itself whatever `.env` says.
- It runs with no sign-in, on 127.0.0.1 only. Do not publish the port.

## How a section goes

1. The start screen ranks the five sections by how little each needs from you this week ("Quickest start"), and offers "Draft them all, quickest first".
2. **Fetch:** it carries last week's form forward and fetches the CBK Weekly Bulletin and the CBK tables itself.
3. **Your inputs:** it asks only for what is still missing, one card at a time (upload, a value, a pasted or grid table, values to confirm, snips). "skip" moves on; a skipped item is marked missing in the draft.
4. **Draft and check:** the real run events stream in as they happen.
5. **Word file:** the result card counts what matched, what is flagged and what to check by eye, lists the parts it could not write, and downloads the section's Word file.

Every failure is a card with what happened, why, what to do, a command to copy where one helps, and buttons (Try again, Upload it, Check again). The job aid is a right-hand panel like the main tool's (purpose, what you can do, worth knowing), with a spotlight tour; both are in the top bar ("Take a Tour" and the ? button), and the panel opens once on a first visit. Both are written per page in `static/help.js`; change that file when the screens change.

Every call the page makes goes through `api()` in `static/app.js`: once it takes longer than 0.4 seconds, a banner at the top of the screen says what it is doing and fades away when it is done. Name a new call in `WAITS` there. A step that shows its own line in a message (`working()`) passes `quiet: true`; only the jobs that take a minute or more pass `timer: true` and count the time.

## Tests

```powershell
cd agentic
python -m pytest -q -p no:cacheprovider test_server.py
```

The first Fixed Income draft on a new data folder also reads the earlier weeks its charts need: CBK's T-bill results since 2023 and two years of weekly bulletins (kept in `data/chart_history`), and the interbank rates in the week's fixed income workbook. That takes about 20 minutes once; later drafts skip the CBK files.

## Tools (replacing the old pages)

The side panel has a **Tools** group. **MMF ranking** asks for today's newspaper snip, reads it (about a minute), then asks one question at a time about what it cannot settle (an unreadable cell, a fund on the page twice, a fund not on the list, a listed fund missing from today's paper), and makes the one-page PDF. Tools use the **main tool's data folder** (`backend/data`, or the folder in `CYTONN_MAIN_DATA`), so the fund list and every earlier ranking carry over. Everything else the assistant writes stays in `agentic/data`.

**T-bills** and **T-bonds** show when CBK was last checked and the history of notices and emails; "check CBK now" drafts the Word notice and never emails. The automatic watch and its emails are **off**. Set `CYTONN_NOTICE_WATCH=1` only after the old tool's watch is stopped, or the team is emailed twice. It emails the Fixed Income recipients kept in the main tool's `app.db` (local SQLite; recipients kept only in the hosted database are not read), using the SMTP settings in `.env`.

## Sign-in, roles and the weekly round

Sign-in is **on** when `CYTONN_JWT_SECRET` is set (`CYTONN_REQUIRE_AUTH=0` turns it off). Accounts, roles and section assignments are kept in the main tool's local `app.db`; accounts that exist only in the hosted database are not read. Create the first admin from this folder, then invite the rest from the Admin page:

    python accounts.py you@example.com "Your Name"

Analysts get the chat, reviewers get "Who drafts what" and Downloads (read only), admins get both plus Admin. Assigning a section emails that analyst a link to its draft page. Automatic work is off until `.env` has `CYTONN_AUTO_DRAFT_ENABLED=1`, the old tool's own switch, and sign-in is on. It then does what the old tool did: picks up the KCB files from the mailbox (`CYTONN_INGEST_*`), drafts **Digital Payments only** (the one section that needs nothing from an analyst: `NEEDS_NO_ANALYST_INPUT` in `backend/api/scheduler.py`) from Saturday 00:15 and emails its Word file to whoever holds the section, flagged or not, marked as an unapproved draft; a draft someone already made for the week is kept instead. The other sections are never drafted automatically: their analysts get a request, reminders and the missing or late alerts, and watches CBK for the auction notices. A local-model draft is never attached or sent as a section. Turn it on in one app only: with the old server also running it, everyone gets two emails. Drafts work as in the main tool: `CYTONN_DRAFT_CONCURRENCY` (default 3, 1 to 6) run at once, then up to `CYTONN_DRAFT_QUEUE_MAX` (default 20) wait their turn and start by themselves; past that a draft is refused. A draft stuck for over an hour gives its seat to the next one that finds every seat taken, as in the main tool. Saved conversations are shared by everyone who signs in.

## Review and approval

After a draft, send "review": each flagged item is shown with keep, needs fixing, change to, remove and skip, then "approve" or "reject". A file downloaded before approval says it is a draft for review.

Downloading is not approving. A draft that left the app is "downloaded, not approved" until someone approves it as it is or an edited version comes in. An edited Word file is picked up from the intake mailbox (`CYTONN_INGEST_*`, and only with `CYTONN_INGEST_ALLOWED_SENDERS` set): on every automatic look, when a section with a draft is opened, and when a section is prepared. `edited.py` matches it to its section and week by a mark in the file's properties, else by its text, and keeps the newest one sent as the section's version with the list of what it changed. It is never an approval: the analyst still presses Approve this version. Ignored: an unchanged copy of the draft, a file holding two or more sections, Word files that are not a draft of ours, and senders not on the list. Uploading the file by hand is the fallback, and does approve. One reminder goes out four hours after a draft leaves unsettled (needs automatic work on). An admin can download the corrections by section and week from Activity. The whole report is still made from the tool's own drafts, and the page names the sections that have an edited version.
