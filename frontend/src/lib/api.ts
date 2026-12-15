import { type ChatApi, parseJob, parseListing } from "./chat";
import { fileNameOf } from "./rows";
import type {
  AddedSource,
  AnalystForm,
  AnalystRow,
  AppConfig,
  ChartSeriesFile,
  EquitiesCompanies,
  Decision,
  DismissReason,
  Drafting,
  ExportStatus,
  FixResult,
  Notable,
  Overview,
  PreviousWeeks,
  RejectedDraftNotes,
  ReportChoice,
  Review,
  Run,
  SentenceResult,
  SourceInput,
  SourceMeta,
  SnipsListing,
  SourcesListing,
  WeeklyInputs,
  Gathered,
} from "./types";

import { clearAuth, getToken } from "./auth";
import type { AuthUser } from "./auth";

/** Empty by default: the page calls its own origin, and Vite proxies /api to the backend (vite.config.ts). */
export const API_BASE = ((import.meta.env.VITE_API_URL as string | undefined) ?? "").replace(/\/$/, "");
/** The address named when the API cannot be reached. */
const API_NAME = API_BASE || (typeof window === "undefined" ? "" : window.location.origin);

const READ_TIMEOUT_MS = 30_000;
/** An upload is read and checked by the API before it answers (a workbook takes a few seconds). */
const UPLOAD_TIMEOUT_MS = 180_000;

/** One problem the API names beside an error's sentence: a stable code, a short headline, and the part of the screen it belongs to (or null). */
export interface ApiProblem {
  code: string;
  headline: string;
  target: string | null;
}

/**
 * The `problems` an error body carries, or [] when it has none. Anything that is not a list of well-formed problems is
 * ignored whole (an entry missing its code or headline, or with a target that is neither text nor null, makes the list [])
 * so a client never acts on half of one.
 */
export function parseProblems(body: unknown): ApiProblem[] {
  const list = (body as { problems?: unknown } | null)?.problems;
  if (!Array.isArray(list)) return [];
  const out: ApiProblem[] = [];
  for (const entry of list) {
    const p = entry as Partial<ApiProblem> | null;
    if (!p || typeof p.code !== "string" || typeof p.headline !== "string") return [];
    if (p.target !== null && p.target !== undefined && typeof p.target !== "string") return [];
    out.push({ code: p.code, headline: p.headline, target: p.target ?? null });
  }
  return out;
}

/** `status` is null when no HTTP response arrived (network down, API not running, timeout). `problems` is empty unless the API named some. */
export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number | null,
    readonly problems: ApiProblem[] = [],
  ) {
    super(message);
    this.name = "ApiError";
  }
}

// Told about a failed write that named its problems (main.ts installs the attention store here). Never called for a read,
// so polling and page loads never open a dialog or move the page; the error is thrown to its caller either way.
let onFailure: ((problems: ApiProblem[]) => void) | null = null;

/** Install what is told about a failed write's problems (lib/attention.ts `raise`, from main.ts). */
export function setFailureHandler(handler: ((problems: ApiProblem[]) => void) | null): void {
  onFailure = handler;
}

function failed(message: string, status: number, problems: ApiProblem[], write: boolean): ApiError {
  if (write && problems.length > 0) {
    try {
      onFailure?.(problems);
    } catch {
      /* the screen's own handling of the error goes on regardless */
    }
  }
  return new ApiError(message, status, problems);
}

function detailText(body: unknown, fallback: string): string {
  const detail = (body as { detail?: unknown } | null)?.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    // FastAPI validation errors: [{ loc, msg, type }, ...]
    return detail.map((d) => (d as { msg?: string }).msg ?? JSON.stringify(d)).join("; ");
  }
  return fallback;
}

async function request<T>(path: string, init: RequestInit = {}, timeoutMs = READ_TIMEOUT_MS): Promise<T> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  let res: Response;
  try {
    const token = getToken();
    const authHeaders: Record<string, string> = token ? { Authorization: `Bearer ${token}` } : {};
    res = await fetch(`${API_BASE}${path}`, {
      ...init,
      headers: { "Content-Type": "application/json", ...authHeaders, ...init.headers },
      signal: controller.signal,
      cache: "no-store",
    });
  } catch (err) {
    if ((err as Error).name === "AbortError") {
      throw new ApiError(`The server did not answer within ${Math.round(timeoutMs / 1000)} seconds. A change you made may or may not have been saved: reload the page to check, then try again.`, null);
    }
    throw new ApiError(`Could not reach the report tool's server (${API_NAME}). Check that it is running, then try again.`, null);
  } finally {
    clearTimeout(timer);
  }
  if (!res.ok) {
    // A login that has expired (or a user removed by the admin): back to the sign-in page rather than a wall of errors.
    if (res.status === 401 && getToken() && !path.startsWith("/api/auth/")) {
      clearAuth();
      window.location.assign("/");
    }
    let body: unknown = null;
    try {
      body = await res.json();
    } catch {
      /* not JSON: keep the status text */
    }
    const write = (init.method ?? "GET").toUpperCase() !== "GET";
    throw failed(detailText(body, `${res.status} ${res.statusText}`), res.status, parseProblems(body), write);
  }
  return (await res.json()) as T;
}

export const getConfig = async (): Promise<AppConfig> => {
  const config = await request<AppConfig>("/api/config");
  // An API from before `provider_problem` existed omits it: fall back to the one check it did report.
  const problem = config.provider_problem ?? (config.provider_valid ? null : `Unknown CYTONN_LLM_PROVIDER value “${config.provider}”.`);
  return { ...config, provider_problem: problem };
};

/** The weekly report with no period label: what the screen showed before report types existed. */
export const WEEKLY_REPORT: ReportChoice = { type: "weekly", period: "", kind: null };

const reportQuery = (report: ReportChoice) => {
  const q = new URLSearchParams({ report_type: report.type });
  if (report.period) q.set("period", report.period);
  if (report.kind) q.set("kind", report.kind);
  return q.toString();
};

/** One report's sections at a glance, with its review for this period (if any). A period that does not fit is a 422. */
export const getOverview = async (report: ReportChoice = WEEKLY_REPORT): Promise<Overview> => {
  const overview = await request<Overview>(`/api/sections?${reportQuery(report)}`);
  // An API from before `drafting` existed omits it; absent means nothing is drafting, never undefined. The list names
  // the section `section`; the screens read it as `slug`, as they always have.
  const list = (overview.drafting_list as unknown as (Drafting & { section: string })[] | undefined) ?? undefined;
  return { ...overview, drafting: overview.drafting ?? null, drafting_list: list?.map((e) => ({ ...e, slug: e.section })) };
};

/**
 * Start a draft of one section of one report with the real pipeline, and get its run id back at once; the run view
 * then shows the draft as it happens. Focus of the Week needs the analyst's topic.
 * `provider` is the provider this screen told the analyst a draft would use: the API refuses the run if it is
 * configured for another, and never takes it as a choice.
 */
export const startRun = (
  slug: string,
  report: ReportChoice,
  input: { topic?: string; sections?: string; provider?: string } = {},
) =>
  request<{ run_id: string; state: "running" | "queued"; position: number | null }>("/api/runs", {
    method: "POST",
    body: JSON.stringify({ ...input, section: slug, report_type: report.type, period: report.period || null, kind: report.kind }),
  });

/** Take a queued run out of the queue. A running draft cannot be stopped (409). */
export const cancelRun = (runId: string) => request<{ run_id: string; status: string }>(`/api/runs/${runId}/cancel`, { method: "POST" });

const sourcesQuery = (slug: string, report: ReportChoice, sections?: string) => {
  const q = new URLSearchParams(reportQuery(report));
  q.set("section", slug);
  if (sections?.trim()) q.set("sections", sections);
  return q;
};

/** The weekly Equities part's listed banks and insurers, and whether each one's website is set. */
export const getEquitiesCompanies = () => request<EquitiesCompanies>("/api/equities/companies");

/** A section's pieces with the sources supplied for each (Bedrock drafts are written only from these). `sections` is a Focus's typed titles. */
export const getSources = (slug: string, report: ReportChoice, sections?: string) =>
  request<SourcesListing>(`/api/sources?${sourcesQuery(slug, report, sections)}`);

/** Supply one source for one piece: a url alone is fetched (approved sites only), a url with a date and text is kept as pasted. A refusal is a plain sentence. */
export const addSource = (slug: string, report: ReportChoice, subject: string, input: SourceInput, sections?: string) =>
  request<AddedSource>("/api/sources", {
    method: "POST",
    body: JSON.stringify({
      section: slug,
      subject,
      report_type: report.type,
      period: report.period || null,
      sections: sections?.trim() ? sections : null,
      url: input.url,
      date: input.date || null,
      text: input.text || null,
      title: input.title || null,
    }),
  });

/** Look again for one piece's sources (the gather step a draft runs). Refused while a draft is running; once an hour per piece. */
export const gatherSources = (slug: string, report: ReportChoice, subject: string, sections?: string) =>
  request<Gathered>("/api/sources/gather", {
    method: "POST",
    body: JSON.stringify({ section: slug, subject, report_type: report.type, period: report.period || null, sections: sections?.trim() ? sections : null }),
  }, UPLOAD_TIMEOUT_MS);

const snipsPath = (week: string) => `/api/snips/${encodeURIComponent(week)}`;
export const getSnips = (week: string) => request<SnipsListing>(snipsPath(week));
/** Upload one image for one sector: the file is the request body. The API checks its first bytes, size and the sector's count. */
export const uploadSnip = (week: string, sector: string, file: File) =>
  request<SnipsListing>(`${snipsPath(week)}/${encodeURIComponent(sector)}?filename=${encodeURIComponent(file.name.slice(0, 200))}`,
    { method: "PUT", body: file, headers: { "Content-Type": "application/octet-stream" } }, UPLOAD_TIMEOUT_MS);
/** One vision call (unless the image was read before). It waits for a drafting seat, so it can take a while. */
export const readSnip = (week: string, hash: string) => request<SnipsListing>(`${snipsPath(week)}/${hash}/read`, { method: "POST" }, UPLOAD_TIMEOUT_MS);
export const changeSnip = (week: string, hash: string, change: { text?: string; sector?: string; date?: string }) =>
  request<SnipsListing>(`${snipsPath(week)}/${hash}`, { method: "PATCH", body: JSON.stringify(change) });
export const confirmSnip = (week: string, hash: string) => request<SnipsListing>(`${snipsPath(week)}/${hash}/confirm`, { method: "POST" });
export const removeSnip = (week: string, hash: string) => request<SnipsListing>(`${snipsPath(week)}/${hash}`, { method: "DELETE" });
export const snipImageUrl = (week: string, hash: string) => `${API_BASE}${snipsPath(week)}/${hash}/image`;

export const removeSource =(id: string) => request<{ removed: string }>(`/api/sources/${encodeURIComponent(id)}`, { method: "DELETE" });

/** One saved source's facts (the list route's entry for it, without the text). 404 for an id the API does not have. */
export const getSource = (id: string) => request<SourceMeta>(`/api/sources/${encodeURIComponent(id)}`);

/** One saved source's text exactly as saved: the raw route, read by the source page (never shown as the route's own page). */
export async function getSourceText(id: string): Promise<string> {
  let res: Response;
  try {
    res = await fetch(sourceTextUrl(id), { cache: "no-store" });
  } catch {
    throw new ApiError(`Could not reach the review API at ${API_NAME}.`, null);
  }
  if (!res.ok) throw new ApiError(res.status === 404 ? "The saved text of this source could not be found." : "The saved text could not be read.", res.status);
  return res.text();
}

/** Where one source's saved text is served as plain text (a link, never fetched by the app). */
export const sourceTextUrl = (id: string) => `${API_BASE}/api/sources/${encodeURIComponent(id)}/text`;

/** A run's status, events so far, and (once finished) its saved review. 404 once the API has restarted. */
export const getRun = (runId: string) => request<Run>(`/api/runs/${encodeURIComponent(runId)}`);

/** The run's Server-Sent Events stream: every event so far, then each new one, closing when the run ends. */
export const runEventsUrl = (runId: string) => `${API_BASE}/api/runs/${encodeURIComponent(runId)}/events`;

export const getReview = (runId: number) => request<Review>(`/api/reviews/${runId}`);

/** The rejected draft just before this run, with its fix-needed items and notes; null when there is none to show. */
export const getRejectedDraftNotes = (runId: number) => request<RejectedDraftNotes | null>(`/api/reviews/${runId}/rejected-draft-notes`);

/** `note` omitted keeps the item's existing note; a string replaces it (blank clears it). */
/** The picture of a drawn chart, served only while it is the file the review recorded (a changed or missing file is an error). */
export const chartImageUrl = (runId: number, chartId: string) => `${API_BASE}/api/reviews/${runId}/charts/${encodeURIComponent(chartId)}.png`;

/** The series a drawn chart was drawn from, from the same hash-checked store. */
export const getChartSeries = (runId: number, chartId: string) =>
  request<ChartSeriesFile>(`/api/reviews/${runId}/charts/${encodeURIComponent(chartId)}/series`);

/** Set the tool's chart aside for the team's own (use true) or take that back; the whole review comes back. */
export const setTeamChart = (runId: number, chartId: string, use: boolean) =>
  request<Review>(`/api/reviews/${runId}/charts/${encodeURIComponent(chartId)}/team-chart`, { method: "PUT", body: JSON.stringify({ use }) });

/**
 * Check one flagged item against a file: the API re-reads the figures that file feeds (no network, no model), keeps the file
 * and saves a new undecided review; the earlier one is untouched. A refusal or a failed check changes nothing.
 */
export const fixFromInput = (runId: number, index: number, slot: string, file: File) =>
  request<{ review: Review; result: FixResult }>(
    `/api/reviews/${runId}/items/${index}/fix-input?slot=${encodeURIComponent(slot)}&filename=${encodeURIComponent(file.name.slice(0, 200))}`,
    { method: "POST", body: file, headers: { "Content-Type": "application/octet-stream" } },
    UPLOAD_TIMEOUT_MS,
  );

/**
 * Rewrite or remove one flagged sentence by hand. The API checks the figures again (no network, no model) and saves a new
 * undecided review; the earlier one is untouched. A refusal or a failed check changes nothing.
 */
export const changeSentence = (runId: number, index: number, action: "edit" | "remove" | "paragraph", text?: string) =>
  request<{ review: Review; result: SentenceResult }>(`/api/reviews/${runId}/items/${index}/sentence`, {
    method: "POST",
    body: JSON.stringify(action === "remove" ? { action } : { action, text }),
  });

export const removeFinding = (runId: number, index: number) =>
  request<{ review: Review; result: SentenceResult }>(`/api/reviews/${runId}/items/${index}/remove-finding`, { method: "POST" });

/** `acknowledgedFlagged` is how many flagged items the person was shown; the server refuses an approval whose count differs. */
export const decide = (runId: number, decision: Decision, acknowledgedFlagged?: number) =>
  request<Review>(`/api/reviews/${runId}/decide`, {
    method: "POST",
    body: JSON.stringify({ decision, ...(acknowledgedFlagged === undefined ? {} : { acknowledged_flagged: acknowledgedFlagged }) }),
  });

/** "Week ending 2026-10-02": the weekly report period that names its week. */
export const weekPeriod = (weekEnding: string) => `Week ending ${weekEnding}`;

const inputsPath = (weekEnding: string) => `/api/inputs/weekly/${encodeURIComponent(weekEnding)}`;

/** What has been received for one report week. */
export const getInputs = (weekEnding: string) => request<WeeklyInputs>(inputsPath(weekEnding));

/** Upload one input: the file is the request body. The API checks and reads it; a refusal carries its reason. */
export const uploadInput = (weekEnding: string, slot: string, file: File) =>
  request<WeeklyInputs>(
    `${inputsPath(weekEnding)}/${encodeURIComponent(slot)}?filename=${encodeURIComponent(file.name.slice(0, 200))}`,
    { method: "PUT", body: file, headers: { "Content-Type": "application/octet-stream" } },
    UPLOAD_TIMEOUT_MS,
  );

export const checkMailbox = (weekEnding: string) =>
  request<{ checked_messages: number; filed: number; unplaced: string[] }>(`${inputsPath(weekEnding)}/mailbox/check`, { method: "POST" });

export const removeInput = (weekEnding: string, storedName: string) =>
  request<WeeklyInputs>(`${inputsPath(weekEnding)}/${encodeURIComponent(storedName)}`, { method: "DELETE" });

/** Have the API fetch the week's CBK Weekly Bulletin from centralbank.go.ke. */
export const fetchBulletin = (weekEnding: string) =>
  request<WeeklyInputs>(`${inputsPath(weekEnding)}/cbk_bulletin/fetch`, { method: "POST" }, UPLOAD_TIMEOUT_MS);

export const saveInputNotes = (weekEnding: string, notes: { bidding_range?: string; inflation_projection?: string; previous_issue?: string; as_at?: string }) =>
  request<WeeklyInputs>(`${inputsPath(weekEnding)}/notes`, { method: "PUT", body: JSON.stringify(notes) });

const chartPath = (weekEnding: string, key: string) => `${inputsPath(weekEnding)}/charts/${encodeURIComponent(key)}`;

/** Upload a chart image (PNG or JPEG) for one slot, replacing the slot's earlier image. */
export const uploadChart = (weekEnding: string, key: string, file: File) =>
  request<WeeklyInputs>(chartPath(weekEnding, key), {
    method: "PUT", body: file, headers: { "Content-Type": "application/octet-stream" },
  }, UPLOAD_TIMEOUT_MS);

export const removeChart = (weekEnding: string, key: string) =>
  request<WeeklyInputs>(chartPath(weekEnding, key), { method: "DELETE" });

export const saveChartLeadIn = (weekEnding: string, key: string, leadIn: string) =>
  request<WeeklyInputs>(`${chartPath(weekEnding, key)}/lead-in`, { method: "PUT", body: JSON.stringify({ lead_in: leadIn }) });

export const saveChartSource = (weekEnding: string, key: string, source: string) =>
  request<WeeklyInputs>(`${chartPath(weekEnding, key)}/source`, { method: "PUT", body: JSON.stringify({ source }) });

export const chartUploadUrl = (weekEnding: string, key: string, version: string) =>
  `${API_BASE}${chartPath(weekEnding, key)}/image?v=${encodeURIComponent(version)}`;

const analystPath = (weekEnding: string, section: string) =>
  `${inputsPath(weekEnding)}/analyst?section=${encodeURIComponent(section)}`;

/** The "Weekly analyst inputs" form for one section of one report week. */
export const getAnalystInputs = (weekEnding: string, section: string) => request<AnalystForm>(analystPath(weekEnding, section));

/** Have the API fetch one form table from CBK and keep it on the form, marked fetched. */
export const fetchAnalystTable = (weekEnding: string, section: string, key: string) =>
  request<AnalystForm>(`${inputsPath(weekEnding)}/analyst/fetch/${encodeURIComponent(key)}?section=${encodeURIComponent(section)}`, { method: "POST" }, UPLOAD_TIMEOUT_MS);

const fundSnipPath = (weekEnding: string) => `${inputsPath(weekEnding)}/fund-snip`;
const json = (body: unknown) => ({ method: "PUT", body: JSON.stringify(body) });

/** The week's Daily Nation fund page as the card shows it. Answers are checked whole by lib/fundsnip.ts. */
export const getFundSnip = (weekEnding: string) => request<unknown>(fundSnipPath(weekEnding));

export const uploadFundSnip = (weekEnding: string, file: File) =>
  request<unknown>(fundSnipPath(weekEnding), { method: "PUT", body: file, headers: { "Content-Type": "application/octet-stream" } }, UPLOAD_TIMEOUT_MS);

export const deleteFundSnip = (weekEnding: string) => request<unknown>(fundSnipPath(weekEnding), { method: "DELETE" });

/** Read the page (OCR: about a minute). Nothing reaches the form until the analyst confirms. */
export const readFundSnip = (weekEnding: string) => request<unknown>(`${fundSnipPath(weekEnding)}/read`, { method: "POST" }, 600_000);

export const saveFundSnipEdits = (weekEnding: string, edits: { fixes: Record<string, unknown>; typed: { fund: string; rate: string }[] }) =>
  request<unknown>(`${fundSnipPath(weekEnding)}/edits`, json(edits));

/** Keep the corrected table on the form as the analyst's own; the answer is the form, as after any save. */
export const confirmFundSnip = (weekEnding: string, section: string, published: string) =>
  request<AnalystForm>(`${fundSnipPath(weekEnding)}/confirm?section=${encodeURIComponent(section)}`, { method: "POST", body: JSON.stringify({ published }) });

export const fundSnipImageUrl = (weekEnding: string, version: string) => `${API_BASE}${fundSnipPath(weekEnding)}/image?v=${encodeURIComponent(version)}`;

// --- MMF daily ranking (its own page, separate from the weekly fund snip) ---
const mmfPath = "/api/mmf-ranking";
export const getMmfHistory = () => request<unknown>(mmfPath);
export const getMmfDay = (day: string) => request<unknown>(`${mmfPath}/${day}`);
export const uploadMmfSnip = (day: string, file: Blob, source: string) =>
  request<unknown>(`${mmfPath}/${day}?source=${encodeURIComponent(source)}`, { method: "PUT", body: file, headers: { "Content-Type": "application/octet-stream" } }, UPLOAD_TIMEOUT_MS);
export const deleteMmfDay = (day: string) => request<unknown>(`${mmfPath}/${day}`, { method: "DELETE" });
export const readMmfSnip = (day: string) => request<unknown>(`${mmfPath}/${day}/read`, { method: "POST" }, 600_000);
export const putMmfEdits = (day: string, edits: { fixes: Record<string, unknown>; typed: unknown[]; absent?: unknown[] }) =>
  request<unknown>(`${mmfPath}/${day}/edits`, json(edits));
export const generateMmfPdf = (day: string) => request<unknown>(`${mmfPath}/${day}/generate`, { method: "POST" });
export const mmfPdfUrl = (day: string) => `${API_BASE}${mmfPath}/${day}/pdf`;
export const mmfImageUrl = (day: string, version: string) => `${API_BASE}${mmfPath}/${day}/image?v=${encodeURIComponent(version)}`;

export const saveFundList = (include: string[]) => request<unknown>("/api/settings/fund-list", json({ include }));

/** One page fund: put it on the list (include), leave it out (exclude), say it is a list fund under another name (alias, `to`),
 *  or take back the answer given before (reset), so the fund is asked about again.
 *  `currency` picks the list it is written to: the shilling and USD tables are ranked from lists of their own. */
export const decideFund = (pageName: string, decision: "include" | "exclude" | "alias" | "reset", currency: "KES" | "USD" = "KES", to?: string) =>
  request<unknown>("/api/settings/fund-list/decide", { method: "POST", body: JSON.stringify({ page_name: pageName, decision, currency, ...(to ? { to } : {}) }) });

export interface AnalystChanges {
  /** A field left out is kept; null clears it. */
  fields?: Record<string, string | null>;
  /** Pasted lines, or a grid's rows; null clears the table. */
  tables?: Record<string, { text: string } | { rows: AnalystRow[] } | null>;
  /** Carried or suggested values to accept as they stand. */
  confirm?: string[];
  /** Stored items to retire with a reason. */
  retire?: { point_id: number; reason: string }[];
}

/** Save what was typed. The API checks every value; a refusal lists each reason on its own line and stores nothing. */
export const saveAnalystInputs = (weekEnding: string, section: string, changes: AnalystChanges) =>
  request<AnalystForm>(analystPath(weekEnding, section), { method: "PUT", body: JSON.stringify(changes) }, UPLOAD_TIMEOUT_MS);

/** Start this week's form from last week's. A weekly-changing value is carried unconfirmed. 409 if there is nothing to carry. */
export const carryAnalystInputs = (weekEnding: string, section: string) =>
  request<AnalystForm>(`${inputsPath(weekEnding)}/analyst/carry?section=${encodeURIComponent(section)}`, { method: "POST" }, UPLOAD_TIMEOUT_MS);

/** Have the API work out a running total (last week's saved total plus this week's figure) and keep it, unconfirmed. */
export const suggestAnalystInput = (weekEnding: string, section: string, field: string) =>
  request<AnalystForm>(
    `${inputsPath(weekEnding)}/analyst/suggest/${encodeURIComponent(field)}?section=${encodeURIComponent(section)}`,
    { method: "POST" },
    UPLOAD_TIMEOUT_MS,
  );

const exportPath = (period: string) => `/api/export/weekly${period ? `?period=${encodeURIComponent(period)}` : ""}`;

/** Whether the week's report can be exported: every weekly section's state. */
export const getExportStatus = (period: string) => request<ExportStatus>(exportPath(period));

/** Every fully approved weekly week, newest first, and the week the overview opens on. */
export const getPreviousWeeks = () => request<PreviousWeeks>("/api/previous/weekly");

// ---- The analyst chat (one conversation per report, period and section) ----

const unexpected = () => new ApiError("The server's answer about the conversation was not in the shape this page expects. Reload the page, and tell the team if it happens again.", null);
const jobBody = (body: unknown) => (body as { job?: unknown } | null)?.job;

/** What the section needs for the week, worked out now (not the saved card). The page checks the shape (parseReadiness in chatcards.ts). */
export const getReadiness = (jobId: number) => request<{ readiness: unknown }>(`/api/jobs/${jobId}/readiness`);

/** The same check for a section and week with no conversation (the prepare page): it opens no job and calls no model.
 *  `conversation` says whether a conversation for them already holds more than its recorded snapshot. */
export const getSectionReadiness = (section: string, period: string) =>
  request<{ readiness: unknown; conversation: boolean }>(`/api/sections/${encodeURIComponent(section)}/readiness?${new URLSearchParams({ period }).toString()}`);

/** The four calls the chat page makes. Each answer is checked whole; one that is not as expected is an error, never half used. */
export const chatApi: ChatApi = {
  async open(section, period) {
    const body = await request<{ job: unknown; created?: boolean }>("/api/jobs", { method: "POST", body: JSON.stringify({ section, report_type: "weekly", period }) });
    const job = parseJob(body.job);
    if (!job) throw unexpected();
    return { job, created: body.created === true };
  },
  async list(jobId, after) {
    const got = parseListing(await request<unknown>(`/api/jobs/${jobId}/messages?after=${after}`));
    if (!got) throw unexpected();
    return got;
  },
  async send(jobId, content) {
    const body = await request<{ seq?: unknown; job?: unknown }>(`/api/jobs/${jobId}/messages`, { method: "POST", body: JSON.stringify({ content }) });
    const job = parseJob(body.job);
    if (!job || typeof body.seq !== "number") throw unexpected();
    return { seq: body.seq, job };
  },
  async raise(jobId) {
    const job = parseJob(jobBody(await request<unknown>(`/api/jobs/${jobId}/raise-budget`, { method: "POST" })));
    if (!job) throw unexpected();
    return { job };
  },
};

/** The weekly report as a Word file: every section whose draft is finished, approved or not. 409 when none is. */
export const exportWeekly = (period: string) => postForFile(exportPath(period), "cytonn-weekly.docx");

/** Hand a downloaded file to the browser under its own name. */
export function saveFile({ blob, name }: { blob: Blob; name: string }) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}

/** One weekly section's finished draft as its own Word file. 409, with the reason, until its draft is finished. */
export const exportSection = (period: string, slug: string) =>
  postForFile(`/api/export/weekly/${encodeURIComponent(slug)}${period ? `?period=${encodeURIComponent(period)}` : ""}`, `cytonn-weekly-${slug}.docx`);

/** This week's rows from the history store as an .xlsx. 422 for a day that is not a Friday, 409 when an uploaded workbook cannot be read. */
export const exportWeeklyRows = (weekEnding: string) => postForFile(`/api/export/weekly-rows/${encodeURIComponent(weekEnding)}`, "weekly-rows.xlsx");

async function postForFile(path: string, fallbackName: string): Promise<{ blob: Blob; name: string }> {
  let res: Response;
  try {
    const token = getToken();
    const headers: Record<string, string> = token ? { Authorization: `Bearer ${token}` } : {};
    res = await fetch(`${API_BASE}${path}`, { method: "POST", cache: "no-store", headers });
  } catch {
    throw new ApiError(`Could not reach the report tool's server (${API_NAME}). Check that it is running, then try again.`, null);
  }
  if (!res.ok) {
    let body: unknown = null;
    try {
      body = await res.json();
    } catch {
      /* not JSON: keep the status text */
    }
    throw failed(detailText(body, `${res.status} ${res.statusText}`), res.status, parseProblems(body), true);
  }
  return { blob: await res.blob(), name: fileNameOf(res.headers.get("content-disposition"), fallbackName) };
}

const notablePath = (section: string) => `/api/notable/${encodeURIComponent(section)}`;
const weekQuery = (weekEnding: string) => `week_ending=${encodeURIComponent(weekEnding)}`;

/** The section's "Notable this week" suggestions for one report week, each with the analyst's decision on it. */
export const getNotable = (section: string, weekEnding: string) => request<Notable>(`${notablePath(section)}?${weekQuery(weekEnding)}`);

export interface NotableChoice {
  suggestionId: string;
  decision: "selected" | "dismissed";
  /** A rewording of the headline; selected only. */
  editedHeadline?: string;
  /** Why it was dismissed; dismissed only. */
  dismissReason?: DismissReason;
}

/** Accept (or edit and accept) or dismiss one suggestion. Returns the section's whole list again. */
export const decideNotable = (section: string, weekEnding: string, c: NotableChoice) =>
  request<Notable>(`${notablePath(section)}/decisions?${weekQuery(weekEnding)}`, {
    method: "POST",
    body: JSON.stringify({
      suggestion_id: c.suggestionId,
      decision: c.decision,
      edited_headline: c.editedHeadline ?? null,
      dismiss_reason: c.dismissReason ?? null,
    }),
  });

/** Take a decision back: the suggestion is open again. */
export const restoreNotable = (section: string, weekEnding: string, suggestionId: string) =>
  request<Notable>(`${notablePath(section)}/decisions/${encodeURIComponent(suggestionId)}?${weekQuery(weekEnding)}`, { method: "DELETE" });


// ---- Authentication ----

export interface LoginResult {
  token: string;
  user: AuthUser;
}

export const authLogin = (email: string, password: string) =>
  request<LoginResult>("/api/auth/login", { method: "POST", body: JSON.stringify({ email, password }) });

export const authLogout = () => request<{ ok: true }>("/api/auth/logout", { method: "POST" });

export const authMe = () => request<AuthUser>("/api/auth/me");

export const authSetPassword = (token: string, password: string) =>
  request<{ ok: true }>("/api/auth/set-password", { method: "POST", body: JSON.stringify({ token, password }) });

export const authForgotPassword = (email: string) =>
  request<{ ok: true }>("/api/auth/forgot-password", { method: "POST", body: JSON.stringify({ email }) });

// ---- Admin user management ----

export interface AdminUser {
  user_id: number;
  email: string;
  name: string;
  role: string;
  invite_sent_at: string | null;
  password_set_at: string | null;
  created_at: string;
}

export const getUsers = () => request<{ users: AdminUser[] }>("/api/auth/users");

export const addUser = (email: string, name: string, role: string) =>
  request<{ user: AdminUser }>("/api/auth/users", { method: "POST", body: JSON.stringify({ email, name, role }) });

export const removeUser = (userId: number) =>
  request<{ removed: number }>(`/api/auth/users/${userId}`, { method: "DELETE" });

export const resendInvite = (userId: number) =>
  request<{ ok: true }>(`/api/auth/users/${userId}/resend-invite`, { method: "POST" });

export const resetPassword = (userId: number) =>
  request<{ ok: true }>(`/api/auth/users/${userId}/reset-password`, { method: "POST" });

export interface SectionAssignment {
  slug: string;
  title: string;
  name: string;
  current_analyst: string | null;
}

export interface AutoScheduleConfig {
  enabled: boolean;
  ingest_enabled: boolean;
  timezone: string;
  poll_minutes: number;
  max_retries: number;
  retry_minutes: number;
  start_fri: string;
  dp_ready_sat: string;
  cutoff_sat: string;
  end_sat: string;
  next_run_at: string | null;
}

export interface AutoRunStatus {
  report_type: string;
  period: string;
  section: string;
  section_title: string;
  status: string;
  run_id: string | null;
  review_id: number | null;
  attempts: number;
  last_error: string | null;
  next_retry_at: string | null;
  notified_at: string | null;
  updated_at: string | null;
}

export interface AdminScheduleResponse {
  schedule: AutoScheduleConfig;
  period: string;
  assignments: SectionAssignment[];
  runs: AutoRunStatus[];
}

export const getAdminSchedule = () => request<AdminScheduleResponse>("/api/admin/schedule");

export interface AssignmentsResponse {
  period: string;
  assignments: SectionAssignment[];
  analysts: { email: string; name: string; role: string }[];
  required: Record<string, string[]>;
  writes_own: string[];
}

export const getAssignments = () => request<AssignmentsResponse>("/api/assignments");

export const saveSectionAssignments = (assignments: Record<string, string | null>) =>
  request<{ assignments: SectionAssignment[]; emailed: string[] }>("/api/assignments", {
    method: "PUT",
    body: JSON.stringify({ assignments }),
  });

export const runAutoDraftNow = () =>
  request<{ period: string; runs: AutoRunStatus[] }>("/api/admin/schedule/run-now", { method: "POST" });

// --- T-bond results notice (Fixed Income; a Word file per auction, from CBK's results) ---
export interface TbondNotice {
  value_date: string;
  kind: "primary" | "switch" | "tbill";
  bonds: string[];
  paragraphs: string[];
  grid: string[][];
  warnings: string[];
  source_url: string | null;
  docx_url?: string;
}
export interface TbondNotices {
  day: string;
  notices: TbondNotice[];
  warnings: string[];
}
export type NoticeKind = "tbond" | "tbill";
export interface NoticeStep {
  label: string;
  status: "running" | "done" | "failed" | "skipped";
  detail: string;
  seconds: number;
}
export interface NoticeJob {
  job_id: string;
  kind: NoticeKind;
  day: string;
  status: "running" | "done" | "failed";
  steps: NoticeStep[];
  result: TbondNotices | null;
  error: string | null;
}
export const startNoticeJob = (kind: NoticeKind, day: string) =>
  request<{ job_id: string }>(`/api/notices/${kind}/jobs?day=${encodeURIComponent(day)}`, { method: "POST" });
export const getNoticeJob = (jobId: string) => request<NoticeJob>(`/api/notices/jobs/${jobId}`);
export interface NoticeHistoryRow {
  value_date: string;
  saved_at: string;
  emailed_at: string | null;
  emailed_to: string[];
  docx_url: string;
}
export const getNoticeHistory = (kind: NoticeKind) => request<{ notices: NoticeHistoryRow[] }>(`/api/notices/${kind}/history`);
export interface NoticeWatchCheck {
  at: string;
  state: "waiting" | "emailed" | "email_failed" | "error" | "unplaced";
  detail: string;
}
export const getNoticeWatchStatus = (kind: NoticeKind) => request<{ check: NoticeWatchCheck | null }>(`/api/notices/${kind}/status`);
export const noticeFileUrl = (path: string) => `${API_BASE}${path}`;
