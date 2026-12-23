-- Schema for the PostgreSQL database (Supabase).  Run by db.open_db() on a connection whose search_path is the schema below.
-- The same tables, columns, CHECKs, UNIQUEs and defaults as schema.sql (SQLite), which stays the reference for what each column means.
-- Dates and JSON are TEXT, as in SQLite.  Every statement is safe to run again.

-- The token in braces is replaced by db.py with the quoted name from CYTONN_DATABASE_SCHEMA (default cytonn).  The
-- tables are in their own schema, never in public, which Supabase exposes through its web API.
CREATE SCHEMA IF NOT EXISTS {schema};

-- ---------------------------------------------------------------------------
-- users: invite-only accounts.  Seeded by the admin; passwords are set by
-- each user through a token link.  Max 12 users (10 analysts + admin + 1).
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS users (
    user_id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    email            TEXT    NOT NULL UNIQUE,
    name             TEXT    NOT NULL,
    role             TEXT    NOT NULL DEFAULT 'analyst' CHECK (role IN ('admin', 'analyst', 'reviewer')),
    password_hash    TEXT,
    invite_token     TEXT,
    invite_sent_at   TEXT,
    password_set_at  TEXT,
    created_at       TEXT    NOT NULL
);

-- ---------------------------------------------------------------------------
-- login_sessions: one row per sign-in.  The session id itself is only in the
-- user's token; this table keeps its SHA-256, so signing out, a password change
-- or a removed account can end a sign-in before its token runs out.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS login_sessions (
    session_id    TEXT    PRIMARY KEY,   -- SHA-256 hex of the id in the token
    user_id       BIGINT NOT NULL,
    created_at    TEXT    NOT NULL,      -- ISO-8601 UTC
    last_seen_at  TEXT    NOT NULL,      -- ISO-8601 UTC; updated at most every 30 seconds
    expires_at    TEXT    NOT NULL,      -- ISO-8601 UTC
    remember      INTEGER NOT NULL DEFAULT 1,   -- 1 = "Keep me signed in"
    device        TEXT    NOT NULL DEFAULT '',  -- e.g. "Chrome on Windows"
    ended_at      TEXT                   -- set by signing out; NULL while open
);
CREATE INDEX IF NOT EXISTS idx_login_sessions_user ON login_sessions (user_id);

-- ---------------------------------------------------------------------------
-- signin_attempts: failed sign-ins and password reset requests of the last day,
-- counted to slow repeated ones down (api/signin_limit.py).
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS signin_attempts (
    attempt       TEXT    NOT NULL,      -- one attempt is one row for each key it counts against
    key           TEXT    NOT NULL,      -- SHA-256 hex of the browser, account or address
    at            DOUBLE PRECISION NOT NULL,      -- seconds since 1970, UTC
    PRIMARY KEY (attempt, key)
);
CREATE INDEX IF NOT EXISTS idx_signin_attempts_key ON signin_attempts (key, at);

-- ---------------------------------------------------------------------------
-- sections: one row per report section; access and settings are section-based.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS sections (
    name                TEXT    PRIMARY KEY,
    -- Nullable: who is responsible for this section in the current week.  NULL means unassigned.
    current_analyst     TEXT,
    -- Focus-only flag: "analyst" = the analyst supplies the topic; "tool" = the tool finds a candidate.  NULL elsewhere.
    focus_topic_source  TEXT    CHECK (focus_topic_source IN ('analyst', 'tool') OR focus_topic_source IS NULL),
    -- 1 = this section is actively being built in the current sprint.
    in_active_build     INTEGER NOT NULL DEFAULT 0 CHECK (in_active_build IN (0, 1))
);

INSERT INTO sections (name, current_analyst, focus_topic_source, in_active_build)
VALUES
    ('Equities',          NULL, NULL,       0),
    ('Fixed Income',      NULL, NULL,       0),
    ('Digital Payments',  NULL, NULL,       1),
    ('Real Estate',       NULL, NULL,       0),
    ('Focus',             NULL, 'analyst',  0)
ON CONFLICT (name) DO NOTHING;

-- ---------------------------------------------------------------------------
-- coordinator_reviews: one row per drafted-and-checked section awaiting (or past) the analyst's accuracy review.
-- Content and items are JSON text; only what is looked up by gets a column.  Once a decision is recorded the row is
-- frozen (review_store refuses to change it).
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS coordinator_reviews (
    run_id        BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    -- Slug, e.g. 'digital_payments' (not sections.name, which is the display name).
    section       TEXT    NOT NULL,
    -- ISO date (YYYY-MM-DD) the draft was run, not the report week.
    run_date      TEXT    NOT NULL,
    created_at    TEXT    NOT NULL,   -- ISO-8601 UTC
    updated_at    TEXT    NOT NULL,   -- ISO-8601 UTC, last save
    -- NULL until the analyst decides; set together with decided_at.
    decision      TEXT    CHECK (decision IN ('approved', 'rejected') OR decision IS NULL),
    decided_at    TEXT,
    -- compose_section() output, written once and never changed.
    content_json  TEXT    NOT NULL,
    -- Every ReviewItem as a JSON list, with its resolution and note; rewritten on each save.
    items_json    TEXT    NOT NULL,
    -- Which report this review belongs to (report_types.py): with period and section, the review's key.
    report_type   TEXT    NOT NULL DEFAULT 'weekly'
                  CHECK (report_type IN ('weekly', 'monthly', 'quarterly', 'half_year', 'annual', 'companion')),
    -- Normalized period label ("Q3'2026", "H1'2026", "FY'2025", "Weekly #38.2026"); '' only for a weekly review with no label.
    period        TEXT    NOT NULL DEFAULT '',
    CHECK ((decision IS NULL) = (decided_at IS NULL))
);

CREATE INDEX IF NOT EXISTS idx_coordinator_reviews_lookup
    ON coordinator_reviews (section, run_date, decision);

-- SQLite creates this one in its migration, after adding the columns to an old database; here the table is new.
CREATE INDEX IF NOT EXISTS idx_coordinator_reviews_report
    ON coordinator_reviews (report_type, period, section, run_id);

-- ---------------------------------------------------------------------------
-- suggestion_decisions: what the analyst did with each "Notable this week" suggestion (notable/store.py).  One row per
-- week, section and suggestion; a new decision on the same suggestion replaces the old one.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS suggestion_decisions (
    -- The report week's Friday (YYYY-MM-DD) and the section slug.
    week_ending      TEXT NOT NULL,
    section          TEXT NOT NULL,
    -- notable/suggestion.py: a hash of the finding's kind, section, week, series and window.
    suggestion_id    TEXT NOT NULL,
    decision         TEXT NOT NULL CHECK (decision IN ('selected', 'dismissed')),
    -- The analyst's rewording of the headline; only on a selected suggestion, and the original is never changed.
    edited_headline  TEXT CHECK (edited_headline IS NULL OR decision = 'selected'),
    -- Why it was dismissed (optional); only on a dismissed suggestion.
    dismiss_reason   TEXT CHECK (dismiss_reason IS NULL OR decision = 'dismissed'),
    decided_at       TEXT NOT NULL,   -- ISO-8601 UTC
    UNIQUE (week_ending, section, suggestion_id)
);

-- ---------------------------------------------------------------------------
-- draft_runs, run_events, draft_usage: every draft run started with POST /api/runs (api/runs.py writes through to them on each
-- status change and event, run_store.py), so a restart or an old run dropped from memory loses nothing.  run_id is the registry's
-- own id (a uuid in hex), not coordinator_reviews.run_id; review_id is that one.  period is the week or period the draft is for.
-- A run that was queued or running when the process stopped is marked 'interrupted' at the next start.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS draft_runs (
    run_id          TEXT    PRIMARY KEY,
    report_type     TEXT    NOT NULL,
    period          TEXT    NOT NULL DEFAULT '',
    section         TEXT    NOT NULL,
    section_title   TEXT    NOT NULL,
    report_title    TEXT    NOT NULL,
    status          TEXT    NOT NULL CHECK (status IN ('queued', 'running', 'finished', 'failed', 'interrupted')),
    started_at      TEXT    NOT NULL,   -- ISO-8601 UTC; for a queued run, when it joined the queue
    finished_at     TEXT,               -- ISO-8601 UTC; set exactly when the run has ended
    error           TEXT,               -- the failure or interruption sentence the run showed
    review_id       BIGINT,             -- the saved review, once finished
    is_dev_draft    INTEGER CHECK (is_dev_draft IN (0, 1) OR is_dev_draft IS NULL),
    dev_mode_label  TEXT,
    CHECK ((status IN ('queued', 'running')) = (finished_at IS NULL))
);

-- The events the run's screen and stream show, in order (common/run_events.py).  counts_json is the three review counts, or NULL.
CREATE TABLE IF NOT EXISTS run_events (
    run_id       TEXT    NOT NULL,
    seq          INTEGER NOT NULL,
    kind         TEXT    NOT NULL,
    label        TEXT    NOT NULL,
    detail       TEXT,
    counts_json  TEXT,
    event_at     TEXT    NOT NULL,   -- ISO-8601 UTC
    PRIMARY KEY (run_id, seq)
);

-- What a finished draft spent on Amazon Bedrock (the "usage" saved with its review): tokens and calls only.  A draft with no
-- Bedrock call has no row.
CREATE TABLE IF NOT EXISTS draft_usage (
    run_id                      TEXT    PRIMARY KEY,
    model                       TEXT    NOT NULL,
    calls                       INTEGER NOT NULL,
    input_tokens                INTEGER NOT NULL,
    output_tokens               INTEGER NOT NULL,
    calls_without_token_counts  INTEGER NOT NULL DEFAULT 0,
    saved_at                    TEXT    NOT NULL   -- ISO-8601 UTC
);

-- ---------------------------------------------------------------------------
-- report_jobs, job_messages (jobs.py): one job per report type, period and section, and its messages in order.  The three limits
-- are the values in force when the job was opened (CYTONN_JOB_*); agent/loop.py enforces them.  job_messages.job_id refers to
-- report_jobs.job_id (jobs.py checks it; no foreign key, as nowhere else in this schema).
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS report_jobs (
    job_id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    report_type     TEXT    NOT NULL,
    period          TEXT    NOT NULL DEFAULT '',
    section         TEXT    NOT NULL,
    max_tool_calls  INTEGER NOT NULL,   -- per message
    call_budget     INTEGER NOT NULL,   -- model calls over the whole job
    token_budget    INTEGER NOT NULL,   -- input and output tokens over the whole job
    created_at      TEXT    NOT NULL,   -- ISO-8601 UTC
    status          TEXT    NOT NULL DEFAULT 'idle',
    paused_reason   TEXT,
    calls_used      INTEGER NOT NULL DEFAULT 0,
    input_tokens    INTEGER NOT NULL DEFAULT 0,
    output_tokens   INTEGER NOT NULL DEFAULT 0,
    budget_raises   INTEGER NOT NULL DEFAULT 0,
    UNIQUE (report_type, period, section)
);

CREATE TABLE IF NOT EXISTS job_messages (
    job_id       BIGINT NOT NULL,
    seq          INTEGER NOT NULL,   -- 1, 2, 3, ... within one job
    role         TEXT    NOT NULL CHECK (role IN ('user', 'assistant', 'tool')),
    content      TEXT    NOT NULL,
    tool_name    TEXT,               -- a tool turn: which tool
    tool_result  TEXT,               -- a tool turn: what it returned
    created_at   TEXT    NOT NULL,   -- ISO-8601 UTC
    tool_use_id  TEXT,
    tool_input   TEXT,
    usage        TEXT,
    cards        TEXT,
    PRIMARY KEY (job_id, seq)
);

-- ---------------------------------------------------------------------------
-- series, series_points (history/store.py): the weekly history the tool keeps itself, one current point per series and date.
-- A series is a key ('eq.pe', 'fi.mmf.rate') and a subject (a fund or company; '' when it has none) with one unit, fixed for good.
-- A point's value is decimal text.  A correction is a new row: the old one's superseded_by is set to it in the same transaction
-- and the old row is kept.  superseded_by NULL means current.  confirmed_at NULL means the point is not yet used by any reader.
-- source_ref is a source id, a form field or table key, or "<sheet>!<cell>"; for a worked-out point, the working.
-- Confidential series (the P/E series, the fund table, placements) live here and in the data folder only.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS series (
    series_id   BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    key         TEXT NOT NULL,
    subject     TEXT NOT NULL DEFAULT '',
    unit        TEXT NOT NULL,
    section     TEXT NOT NULL,
    cadence     TEXT NOT NULL CHECK (cadence IN ('day', 'week', 'month')),
    label       TEXT NOT NULL,
    created_at  TEXT NOT NULL,   -- ISO-8601 UTC
    UNIQUE (key, subject)
);

CREATE TABLE IF NOT EXISTS series_points (
    point_id       BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    series_id      BIGINT NOT NULL,
    as_of          TEXT   NOT NULL,   -- the point's own date (YYYY-MM-DD)
    week_ending    TEXT   NOT NULL,   -- the report Friday it belongs to
    value          TEXT   NOT NULL,   -- decimal text
    origin         TEXT   NOT NULL CHECK (origin IN ('fetched', 'typed', 'worked_out', 'carried', 'workbook_import')),
    source_kind    TEXT   NOT NULL CHECK (source_kind IN ('source', 'form_field', 'workbook_cell', 'working')),
    source_ref     TEXT   NOT NULL,
    superseded_by  BIGINT,
    confirmed_by   TEXT,
    confirmed_at   TEXT,
    created_at     TEXT   NOT NULL,   -- ISO-8601 UTC
    retired_at     TEXT,              -- set (ISO-8601 UTC) when an analyst retires the point: no reader sees it again
    retired_reason TEXT,              -- the analyst's reason; the row is kept
    CHECK ((confirmed_by IS NULL) = (confirmed_at IS NULL))
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_series_points_current ON series_points (series_id, as_of) WHERE superseded_by IS NULL;
CREATE INDEX IF NOT EXISTS idx_series_points_week ON series_points (week_ending);

-- A database made before the chat columns existed gets them here (a no-op on a new one).  Same columns and meanings as schema.sql.
ALTER TABLE report_jobs
    ADD COLUMN IF NOT EXISTS status        TEXT    NOT NULL DEFAULT 'idle',
    ADD COLUMN IF NOT EXISTS paused_reason TEXT,
    ADD COLUMN IF NOT EXISTS calls_used    INTEGER NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS input_tokens  INTEGER NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS output_tokens INTEGER NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS budget_raises INTEGER NOT NULL DEFAULT 0;
ALTER TABLE job_messages
    ADD COLUMN IF NOT EXISTS tool_use_id TEXT,
    ADD COLUMN IF NOT EXISTS tool_input  TEXT,
    ADD COLUMN IF NOT EXISTS usage       TEXT,
    ADD COLUMN IF NOT EXISTS cards       TEXT;
-- Retiring a point (2026-11-24, history/store.py retire): the same columns as in the CREATE TABLE above.
ALTER TABLE series_points
    ADD COLUMN IF NOT EXISTS retired_at     TEXT,
    ADD COLUMN IF NOT EXISTS retired_reason TEXT;

-- ---------------------------------------------------------------------------
-- auto_runs (auto_store.py): scheduled and manual weekly auto-draft tracking,
-- retry state and per-section analyst notification guard.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS auto_runs (
    report_type    TEXT    NOT NULL,
    period         TEXT    NOT NULL DEFAULT '',
    section        TEXT    NOT NULL,
    status         TEXT    NOT NULL CHECK (status IN ('pending', 'queued', 'running', 'finished', 'failed', 'skipped')),
    run_id         TEXT,
    review_id      BIGINT,
    attempts       INTEGER NOT NULL DEFAULT 0,
    last_error     TEXT,
    next_retry_at  TEXT,
    notified_at    TEXT,
    updated_at     TEXT    NOT NULL,
    PRIMARY KEY (report_type, period, section)
);

-- ---------------------------------------------------------------------------
-- Row level security on, with no policies: Supabase's web API roles (anon, authenticated) see and change nothing here.
-- The app connects as the tables' owner, which row level security does not apply to (so no FORCE).
-- ---------------------------------------------------------------------------
ALTER TABLE sections             ENABLE ROW LEVEL SECURITY;
ALTER TABLE coordinator_reviews  ENABLE ROW LEVEL SECURITY;
ALTER TABLE suggestion_decisions ENABLE ROW LEVEL SECURITY;
ALTER TABLE draft_runs           ENABLE ROW LEVEL SECURITY;
ALTER TABLE run_events           ENABLE ROW LEVEL SECURITY;
ALTER TABLE draft_usage          ENABLE ROW LEVEL SECURITY;
ALTER TABLE report_jobs          ENABLE ROW LEVEL SECURITY;
ALTER TABLE job_messages         ENABLE ROW LEVEL SECURITY;
ALTER TABLE series               ENABLE ROW LEVEL SECURITY;
ALTER TABLE series_points        ENABLE ROW LEVEL SECURITY;
ALTER TABLE users                ENABLE ROW LEVEL SECURITY;
ALTER TABLE auto_runs            ENABLE ROW LEVEL SECURITY;
ALTER TABLE login_sessions       ENABLE ROW LEVEL SECURITY;
ALTER TABLE signin_attempts      ENABLE ROW LEVEL SECURITY;
