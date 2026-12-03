export type Status = "flagged" | "not_auto_verified" | "clean";
export type Resolution = "accept" | "fix_needed" | null;
export type ItemKind =
  | "table_row"
  | "outlook_stat"
  | "highlight_claim"
  | "claim"
  | "unavailable_part"
  | "supplied_text"
  | "computed_figure"
  | "carried_text"
  | "piece_check"
  | "chart"
  | "workbook_quarter";

// ---- Report types (report_types.py): which report a review belongs to ----

export const REPORT_TYPES = ["weekly", "monthly", "quarterly", "half_year", "annual", "companion"] as const;
export type ReportType = (typeof REPORT_TYPES)[number];

/** What the analyst picked: a report type, its period label, and (companion reports only) which report. */
export interface ReportChoice {
  type: ReportType;
  period: string;
  kind: string | null;
}

export interface ReportTypeInfo {
  slug: ReportType;
  title: string;
  /** The real issue this type was verified against. */
  published_as: string;
  period_hint: string;
  period_required: boolean;
  /** The most recent period of this type that has ended (the API's suggestion; "" for weekly labels). */
  suggested_period: string;
}

export interface CompanionKind {
  slug: string;
  title: string;
  issue: string;
  published: string;
}
export type Decision = "approved" | "rejected";

export interface Flag {
  kind: string;
  scope: string;
  subject: string;
  field: string | null;
  message: string;
  drafted: unknown;
  expected: string | null;
  source_value: unknown;
  decimals: number | null;
  sources: { source: string; value: unknown; normalized: unknown }[];
}

/** One input of a computed figure: its value, where it was read, and (if any) a second reading of it. */
export interface FigureInput {
  value: unknown;
  origin: "source" | "analyst_input" | "ocr";
  source: string;
  second?: { value: unknown; source: string; origin?: string } | null;
  /** An OCR reading's own hint of what to check it against (may name the page's address). */
  check?: string;
}

export interface ClaimContext {
  text?: string;
  url?: string;
  title?: string;
  cited_text?: string;
  /** Computed figures only: what the figure was worked out from. */
  inputs?: Record<string, FigureInput>;
  note?: string;
  /** A sentence the reviewer rewrote by hand: when, and the wording it replaced. */
  edited_at?: string;
  was?: string;
  /** A sentence the reviewer took out: when. */
  removed_at?: string;
  /** A claim quoted from a supplied source (Bedrock): which saved source, its fingerprint, and where and when it is from. */
  source_id?: string;
  sha256?: string;
  fetched_at?: string;
  host?: string;
  published_date?: string;
  origin?: "fetched" | "pasted" | "found";
  source_flags?: string[];
}

// ---- Supplied sources (GET/POST/DELETE /api/sources) ----

export interface SourceMeta {
  id: string;
  subject: string;
  /** The Friday the source is filed under. */
  week_end: string;
  url: string;
  host: string;
  title: string;
  /** YYYY-MM-DD, or "" when the page does not say and nobody typed it. */
  published_date: string;
  /** UTC with an offset; shown in East Africa Time. */
  fetched_at: string;
  origin: "fetched" | "pasted" | "found" | "snip";
  sha256: string;
  chars: number;
  flags: string[];
}

/** The last time the gather step looked for a piece's sources: counts and a time only. Null (or absent) when it never has. */
export interface GatherLook {
  looked_at: string | null;
  found: number;
  /** False when the search service is not set up, so nothing was searched. */
  searched: boolean;
}

export interface SourcePiece {
  subject: string;
  end: string;
  week_end: string;
  sources: SourceMeta[];
  gather?: GatherLook | null;
}
export interface EquitiesCompanies {
  companies: { name: string; type: "bank" | "insurer"; domain: string; ir: string; set: boolean }[];
  searches: number;
  pages: number;
}
/** One uploaded Real Estate snip. `text` is null until the model has read it; only a confirmed snip is used as a source. */
export interface SnipMeta {
  hash: string;
  filename: string;
  sector: string;
  text: string | null;
  /** YYYY-MM-DD the analyst gave, or "" for the report week. */
  date: string;
  confirmed: boolean;
  /** Set for an uploaded PDF; absent for an image. */
  kind?: "pdf";
  file_sha?: string;
  size?: number;
  pages?: number;
  uploaded_at?: string;
  /** Quotes checked word for word against their page; only these are used. */
  passages?: { page: number; quote: string }[];
  /** Quotes the model returned that were not word for word on their page, so were dropped. */
  dropped?: number;
  ocr_pages?: number[];
}

export interface SnipsListing {
  week_ending: string;
  sectors: { id: string; label: string }[];
  max_per_sector: number;
  max_bytes: number;
  pdf_max_bytes: number;
  pdf_max_pages: number;
  snips: SnipMeta[];
  warnings?: string[];
}

export interface SourcesListing {
  section: string;
  title: string;
  /** False for a section that is not written from sources (the Executive Summary). */
  uses_sources: boolean;
  pieces: SourcePiece[];
  approved_sites: string[];
}

export interface AddedSource {
  source: SourceMeta;
  subject: string;
  end: string;
  week_end: string;
  sources: SourceMeta[];
}

/** POST /api/sources/gather: the pages the gather step saved, why it looked at nothing (or null), and the piece's sources. */
export interface Gathered {
  found: number;
  reason: string | null;
  added: SourceMeta[];
  subject: string;
  end: string;
  week_end: string;
  sources: SourceMeta[];
  gather?: GatherLook | null;
}

/** What one source is added with: a url alone is fetched, a url with a date and text is kept as pasted. */
export interface SourceInput {
  url: string;
  date?: string;
  text?: string;
  title?: string;
}

export interface ReviewItem {
  index: number;
  kind: ItemKind;
  ref: string;
  status: Status;
  /** Flag objects when flagged, the fixed note when not auto-verified, null when clean. */
  detail: Flag[] | string | null;
  resolution: Resolution;
  resolution_note: string | null;
  /** The uploads that can fix this item (named as the inputs panel names them); empty or absent for most items. */
  fix_slots?: { slug: string; title: string }[];
  /** Where on the start screen this item is fixed: a form field or table, an upload slot or a snip sector; empty for most. */
  fix_inputs?: { panel: "analyst-form" | "inputs-panel" | "snips"; key: string }[];
  /** True for a flagged sentence of a drafted piece that the reviewer can rewrite or remove by hand. */
  edit_sentence?: boolean;
  edit_paragraph?: boolean;
  /** True for a claim of a model-drafted piece that the reviewer can take out of the draft whole. */
  remove_finding?: boolean;
  context: ClaimContext;
}

/** A whole drafted piece the reviewer took out of the draft (weekly/sentence_edit.remove_finding). */
export interface RemovedFinding {
  headline: string;
  at: string;
}

export interface Claim {
  text: string;
  url: string;
  title: string;
  cited_text: string;
}

export interface HighlightItem {
  numeral: string;
  kind: "highlight";
  headline: string;
  headline_md: string;
  body_md: string;
  claims: Claim[];
  warnings: string[];
  company: string;
  search_scope: "investor_relations" | "web_fallback" | string;
  ir_domain: string | null;
  drafted_by: string;
}

export interface TableRow {
  company: string;
  ticker: string;
  current_price: string;
  prior_close: string;
  ytd_open: string;
  wow_pct: string;
  ytd_pct: string;
  forward_pe: string;
  flagged: boolean;
  error: string | null;
}

export interface StockTableItem {
  numeral: string;
  kind: "stock_table";
  title: string;
  rows: TableRow[];
}

export interface Outlook {
  text_md: string;
  stats: { key: string; value: string }[];
  warnings: string[];
  drafted_by: string | null;
}

/** Digital Payments' own section shape (highlights, stock table, outlook). */
export interface Section {
  week_start: string;
  week_end: string;
  highlights_found: number;
  highlights_expected: number;
  shortfall: number;
  warnings: string[];
  removed_findings?: RemovedFinding[];
  items: (HighlightItem | StockTableItem)[];
  outlook: Outlook;
}

// ---- Every other section: generic blocks, tables already display-formatted by the API ----

export interface TableColumn {
  key: string;
  label: string;
  numeric: boolean;
}

export interface TableBlock {
  numeral: string;
  role?: string;
  /** Real Estate (weekly) only: the group it is printed under, and on the group's first block its heading ("I. Residential Sector"). */
  group?: string;
  group_heading?: string;
  kind: "table";
  id: string;
  title: string;
  columns: TableColumn[];
  key_field: string;
  /** `typed`: the row's figures match their source, but the source is a cell an analyst typed. */
  rows: (Record<string, string> & { flagged: boolean; error: string | null; typed?: boolean })[];
  source: { name: string; url: string | null; as_of: string | null; via?: string | null };
  footnotes?: string[] | null;
  notes?: string[] | null;
}

/** One figure of a computed paragraph, with what it was made from. */
export interface ComputedFigure {
  key: string;
  label: string;
  display: string;
  note?: string;
  inputs: Record<string, FigureInput>;
}

/** A paragraph the tool worked out from published figures; every figure in it is a review item. */
export interface ComputedBlock {
  numeral: string;
  kind: "computed";
  id: string;
  title: string;
  body_md: string;
  /** Focus of the Week only: "contents" for the list the tool builds from the section titles. */
  role?: string;
  group_heading?: string;
  figures: ComputedFigure[];
  sources: { name: string; url?: string | null }[];
  notes: string[];
}

/** Text copied from the previous issue: always flagged "carried forward, edit before approving". */
export interface CarriedBlock {
  numeral: string;
  kind: "carried";
  id: string;
  title: string;
  body_md: string;
  carried_from: { issue_id?: number | null; url?: string | null; published?: string | null; note?: string };
  /** Focus of the Week: "disclaimer". Real Estate (weekly): "standing", the REITs text carried from the last saved review, one line a list item. */
  role?: string;
  /** Set once the reviewer retyped the paragraph by hand (weekly/sentence_edit.py). */
  edits?: BlockEdit[] | null;
}

export interface NarrativeBlock {
  numeral: string;
  /** Real Estate (weekly) only: the group it is printed under, and on the group's first block its heading ("I. Residential Sector"). */
  group?: string;
  group_heading?: string;
  /** Focus of the Week only: which part of the report this is. "findings" is a section's research notes (claims with their quotes), not report text. A saved older Focus may hold a lead, section or conclusion written by the model. */
  role?: "lead" | "section" | "conclusion" | "findings";
  /** Focus of the Week only: a plain note for the analyst under a section, not a claim or a flag. */
  analyst_note?: string;
  /** Real Estate (weekly): the closing outlook, printed bold italic; every sentence must rest on a cited claim. */
  outlook?: boolean;
  kind: "narrative";
  id: string;
  topic: string;
  headline: string;
  body_md: string;
  claims: Claim[];
  warnings: string[];
  search_scope: string | null;
  preferred_domains: string[];
  drafted_by: string;
  /** Sentences the reviewer rewrote or removed by hand, oldest first. */
  edits?: BlockEdit[] | null;
}

export interface BlockEdit {
  kind: "edited" | "removed";
  at: string;
  was: string;
  now?: string;
}

export interface UnavailableBlock {
  numeral: string;
  kind: "unavailable";
  role?: string;
  /** Real Estate (weekly): the sector this part stands for (a sector with no confirmed snip is not included). */
  sector?: string;
  group_heading?: string;
  id: string;
  title: string;
  reason: string;
  unblock: string;
}

/** Text the analyst supplied (the T-bond bidding range): carried verbatim, never drafted or checked. */
export interface SuppliedBlock {
  numeral: string;
  role?: string;
  kind: "supplied";
  id: string;
  title: string;
  body_md: string;
  supplied_by: string;
  /** Shown beside the text as context only (the NSE curve beside the analysts' bidding range). */
  context?: string | null;
}

/** One bar of a monthly-change chart: the month's average less the month before's, in bps (`display` as printed: "(1.0)"). */
export interface ChartBar {
  month: string;
  label: string;
  bps: string;
  display: string;
  average: string;
  previous: string;
  count: number;
  to_date: boolean;
}

export interface ChartDefect {
  kind: string;
  message: string;
  cells: string[];
  /** A blocking defect is why the chart was not drawn. */
  blocking: boolean;
}

/**
 * A chart the tool draws from the analyst workbook (charts/block.py). Metadata only: the picture and the series come from their
 * own routes. `no_workbook` means no workbook for the week was read (none uploaded, or one for an earlier week or with no date):
 * information, with no review item.
 * `use_team_chart` is true while the analyst has set the tool's chart aside for the team's own.
 */
export interface ChartBlock {
  numeral: string;
  kind: "chart";
  id: string;
  chart_id: string;
  title: string;
  caption: string;
  status: "drawn" | "not_drawn" | "no_workbook";
  unit: "multiple" | "pct";
  use_team_chart: boolean;
  reason: string | null;
  unblock: string | null;
  alt: string | null;
  /** Where the history comes from: an analyst workbook (workbook, sheet, cells) or, with `origin: "store"`, the history store (name, line). */
  source: {
    workbook?: string;
    sheet?: string;
    provenance: string;
    cells?: string | null;
    origin?: "store" | "history" | "reits";
    name?: string;
    line?: string;
  } | null;
  /** "store": drawn from the history store, so it has `lines` and no last value, average or stated cell. "history": the NASI charts drawn
   *  from the history store's weekly figures: one line, a last value and an average, but no workbook cells and no stated average cell. */
  origin?: "store" | "history" | "reits";
  /** "reits": Real Estate's bar chart; each bar pair is a REIT's gain from the inception price and its year-to-date change, as printed. */
  reit_bars?: { reit: string; inception_gain: string; ytd: string }[];
  lines?: { subject: string; points: number; first: string | null; last: string | null; latest: { display: string; value: string; source: string } | null }[];
  /** A monthly-change store chart (the 91-day yield growth): one bar a month, oldest first. */
  bars?: ChartBar[];
  points: number;
  window: { years: number; first: string; last: string; points: number } | null;
  newest_date: string | null;
  last_value: { display: string; value: string; cell: string } | null;
  average: { display: string; value: string; count: number; first: string; last: string; cells: string; from: string; note: string | null } | null;
  stated: { cell: string; value: string | null; formula_range: string | null } | null;
  png_sha256: string | null;
  defects: ChartDefect[];
}

/** The stored series a chart was drawn from: [date, value, cell, display] per point, oldest first. */
export interface ChartSeriesFile {
  chart_id: string;
  week_ending: string;
  workbook?: string;
  sheet?: string;
  unit: string;
  /** A workbook chart: one line of [date, value, cell, display] per point. */
  points?: [string, string, string, string][];
  /** A store chart: each line's points as [date, value, results file, display]. */
  origin?: "store";
  lines?: { subject: string; points: [string, string, string, string][] }[];
  bars?: ChartBar[];
}

export type Block = TableBlock | NarrativeBlock | UnavailableBlock | SuppliedBlock | ComputedBlock | CarriedBlock | ChartBlock;

export interface NotCovered {
  section: string;
  title: string;
  run_id: number;
  tables: string[];
  unavailable: string[];
  further_pieces: string[];
  /** Pieces of the approved section drafted by the local (dev-only) model, carried into the summary or not. */
  dev_pieces: { piece: string; drafted_by: string }[];
}

/** A table of an input file that could not be read and is left out, as the API had it before it made the sentence `text`. */
export interface ExtractionNotice {
  source: string;
  issue_date: string | null;
  sha256: string;
  location: string;
  reason: string;
  text: string;
  /** "source": a figure CBK publishes that came from another source (or is missing); shown as a plain notice. */
  kind?: "source";
  level?: "info" | "warning";
  figure?: string;
  link?: string | null;
  days?: string[];
}

export interface BlocksSection {
  week_start: string;
  week_end: string;
  /** The weekly sections worked out from the week's inputs: the Friday the week ends on. */
  week_ending?: string | null;
  /** Markets Reviews only: the period the section covers. */
  period_start?: string | null;
  period_end?: string | null;
  topic: string | null;
  /** Focus of the Week only: the section titles and whether they were typed or proposed, and the model calls the draft made. */
  outline?: { titles: string[]; source: "typed" | "proposed" };
  model_calls?: number;
  api_requests?: number | null;
  pieces_found: number;
  pieces_expected: number;
  shortfall: number;
  warnings: string[];
  /** Fixed Income and Equities: the bulletin's refused tables as fields. Their sentences are in `warnings` as well. */
  notices?: ExtractionNotice[];
  /** Markets Reviews only: the real issue's chart titles, which the tool does not draw. */
  chart_notes?: string[];
  chart_reference?: string | null;
  /** Executive Summary only: how it is composed, and per included section what the summary leaves out. */
  summary_note?: string | null;
  not_covered?: NotCovered[];
  removed_findings?: RemovedFinding[];
  blocks: Block[];
}

export const isBlocksSection = (s: Section | BlocksSection): s is BlocksSection => "blocks" in s;

/** One stored weekly input: what was received and the date the API read from the file itself. */
export interface InputFile {
  stored_name: string;
  read_date: string | null;
  /** Whether the file's own date is this week's. */
  matches: boolean;
  note: string;
  /** The tables of the file that could not be read, as fields (the bulletin); `note` holds the same as one sentence. */
  notices?: ExtractionNotice[];
  size: number;
  original_name: string;
  received_at: string;
  fetched_from: string | null;
}

export interface InputSlot {
  slug: string;
  title: string;
  kind: "pdf" | "xlsx";
  optional: boolean;
  /** One file per trading day (the KCB IB daily reports). */
  per_day: boolean;
  /** The API can fetch it itself (the CBK Weekly Bulletin). */
  fetchable: boolean;
  help: string;
  received: boolean;
  complete: boolean;
  file?: InputFile | null;
  days?: { date: string; weekday: string; received: boolean; file: InputFile | null }[];
}

/** Whether the week's report can be exported (any section's draft finished), with each weekly section's state. */
export interface ExportStatus {
  period: string;
  ready: boolean;
  /** Why nothing can be exported, when ready is false. */
  reason: string | null;
  all_approved: boolean;
  /** "<Section> (<why>)" for each section the export leaves out. */
  left_out: string[];
  sections: {
    slug: string;
    title: string;
    state: "approved" | "in_review" | "rejected" | "not_drafted";
    run_id: number | null;
    /** Why the section is left out (still drafting, failed, not started, placeholder only), or null. */
    left_out_reason: string | null;
    file_name: string;
  }[];
  is_dev_draft: boolean;
  dev_sections: string[];
  dev_mode_label: string | null;
  can_send: boolean;
  file_name: string;
  charts_missing: number;
}

/** One fully approved weekly week (GET /api/previous/weekly). */
export interface PreviousWeek {
  period: string;
  week_ending: string;
  approved_at: string;
  is_dev_draft: boolean;
  can_export: boolean;
  sections: { slug: string; title: string; run_id: number }[];
}

/** One week the analyst can choose to draft: the coming Friday or one of the last eight. */
export interface WeekChoice {
  week_ending: string;
  period: string;
  status: "not_started" | "in_progress" | "approved";
  approved: number;
  total: number;
}

export interface PreviousWeeks {
  weeks: PreviousWeek[];
  /** The week after the latest fully approved one. Null when none is approved. */
  next_week_ending: string | null;
  /** The latest Friday: where the overview opens when nothing was chosen. Approvals never move it. Never null. */
  default_week_ending: string;
  /** The coming Friday and the last eight, newest first, with how far each has got. */
  choices: WeekChoice[];
}

/** What a re-check from an uploaded file did: each changed figure old then new, and what was left as it was. */
export interface FixResult {
  changes: { block: string; label: string; old: string; new: string }[];
  changed_items: number;
  kept: string[];
  earlier_run_id: number;
  slot: string;
  was_approved: boolean;
}

export interface SentenceResult {
  action: "edit" | "remove" | "paragraph" | "finding";
  changed_items: number;
  earlier_run_id: number;
  was_approved: boolean;
}

/** "This week's inputs" for one report week. */
export interface WeeklyInputs {
  week_ending: string;
  monday: string;
  previous_friday: string;
  /** The day the week's figures are as at: the Friday, the last trading day when it was closed, or the day set by hand. */
  as_at: string;
  previous_as_at: string;
  /** Set when the Friday was a market holiday or the as-at day was chosen by hand. */
  holiday_note: string | null;
  slots: InputSlot[];
  notes: { bidding_range?: string; inflation_projection?: string; previous_issue?: string; as_at?: string };
  max_bytes: number;
  charts: ChartUpload[];
  chart_max_bytes: number;
}

export interface ChartUpload {
  key: string;
  section: string;
  title: string;
  default_lead_in: string;
  lead_in: string;
  source: string;
  has_image: boolean;
  type: "png" | "jpeg" | null;
  size: number | null;
}

/** Where a value came from while it is still what was carried from last week's form, or what was suggested. */
export interface AnalystCarried {
  /** The week it was carried from (ISO date), "suggested" for a worked-out running total, "fetched", or "snip" for a fund table read from the Daily Nation page. */
  from: string;
  /** A suggestion's working, in the API's words. */
  note: string;
  /** The whole item is as carried; false when a grid was edited and only `cells` still are. */
  whole: boolean;
  /** Per row name, the columns still holding the carried value. */
  cells: Record<string, string[]>;
}

export interface WorkbookStale {
  note: string;
  /** The date the workbook carries (ISO), or null when it cannot be read. */
  found: string | null;
  /** The dates this week accepts (ISO): the Friday, and the as-at day in a holiday week. */
  expected: string[];
  /** True when it is the whole uploaded workbook's own date, not one sheet's, that is not this week's. */
  whole?: boolean;
}

/** One typed field of the "Weekly analyst inputs" form, with what an uploaded workbook holds for it. */
export interface AnalystField {
  type: "field";
  key: string;
  label: string;
  kind: "number" | "date" | "names" | "text";
  unit: string;
  min: number | null;
  max: number | null;
  /** Where the analysts read it ("Daily Nation e-paper", "Bloomberg NASI P/E"). */
  source: string;
  help: string;
  /** The part of the section that prints it. */
  used_in: string;
  /** As typed (a list for the large-cap names); null when nothing is typed. */
  value: string | string[] | null;
  workbook: { value: string | string[]; ref: string } | null;
  /** Why the uploaded workbook could not supply it, if it could not. */
  workbook_note: string | null;
  /** The uploaded workbook holds it, but for another week: the API's sentence and the dates it read. */
  workbook_stale?: WorkbookStale | null;
  /** The draft uses the workbook's value even where the form holds one (the fund table and its date). */
  workbook_first?: boolean;
  /** A plain note from the API about how the value was entered (a Saturday fund table date kept as its Friday). */
  notice?: string | null;
  /** Typed values that differ from the uploaded workbook's, in the API's words. */
  differences: string[];
  carried: AnalystCarried | null;
  /** Carried or suggested and not confirmed yet: no draft reads it, and the draft button waits. */
  needs_confirmation: boolean;
  /** A running total the API can work a suggestion out for. */
  suggestable: boolean;
  /** What is used when nothing is typed and no workbook holds it (the fiscal year's start: 1 July; the fund table's source label). */
  default: string | null;
}

export interface AnalystColumn {
  key: string;
  label: string;
  kind: "text" | "number" | "date" | "month" | "rank" | "check";
  unit: string;
  min: number | null;
  max: number | null;
  required: boolean;
}

export type AnalystRow = Record<string, string>;

export interface StoredRedemption {
  point_id: number;
  date: string;
  bond: string;
  kes_m: number;
  source: string;
  confirmed_by: string;
  confirmed_on: string;
  week_ending: string;
}

/**
 * One table of the form: pasted lines (the fund table) or a grid typed cell by cell (the Universe of Coverage).
 */
export interface AnalystTable {
  type: "table";
  key: string;
  label: string;
  mode: "paste" | "grid";
  source: string;
  help: string;
  example: string;
  used_in: string;
  columns: AnalystColumn[];
  /** A grid whose rows are given (the five Eurobond issues); empty for a grid of any number of rows. */
  fixed_rows: { key: string; label: string }[];
  rows: AnalystRow[] | null;
  /** The typed rows as lines the paste box reads back. */
  text: string;
  workbook_rows: AnalystRow[] | null;
  workbook_ref: string | null;
  workbook_note: string | null;
  workbook_stale?: WorkbookStale | null;
  workbook_first?: boolean;
  warnings: string[];
  differences: string[];
  carried: AnalystCarried | null;
  needs_confirmation: boolean;
  /** What a row gets without typing: this Friday's price from KCB IB, last Friday's from the stored week. */
  auto_rows: AnalystRow[] | null;
  auto_note: string;
  /** Active bond redemptions read from the history store. */
  stored_rows?: StoredRedemption[] | null;
}

export type AnalystItem = AnalystField | AnalystTable;

export interface AnalystForm {
  form: string;
  week_ending: string;
  saved_at: string | null;
  groups: { section: string; key: string; title: string; items: AnalystItem[] }[];
  /** Whether each section's workbook is among the week's uploads. */
  workbooks: Record<string, boolean>;
  /** Why an uploaded workbook is ignored (for an earlier week, or undated), as the draft words it; null when none is. */
  workbooks_ignored: Record<string, string | null>;
  /** The Friday before this week's, and whether a form is saved for it to start from. */
  previous_week: string;
  can_carry: boolean;
  /** Carried or suggested values still waiting to be confirmed, on this section's part of the form. */
  unconfirmed: { key: string; label: string }[];
}

export interface StatusCounts {
  total: number;
  unresolved: number;
  fix_needed: number;
}

/** GET /api/reviews/{run_id}/rejected-draft-notes: what was said about the rejected draft just before this one. */
export interface RejectedDraftNotes {
  run_id: number;
  decided_at: string | null;
  entries: { ref: string; resolution: Resolution; note: string | null }[];
}

export interface Review {
  section_slug: string;
  section_title: string;
  /** The report this review belongs to; with the section slug, its key. */
  report_type: ReportType;
  report_title: string;
  /** "" only for a weekly review with no label. */
  period: string;
  run_id: number;
  decision: Decision | null;
  decided_at: string | null;
  locked: boolean;
  is_approvable: boolean;
  is_dev_draft: boolean;
  dev_mode_label: string | null;
  progress: { total: number; resolved: number; unresolved: number; fix_needed: number };
  counts: Record<Status, StatusCounts>;
  section: Section | BlocksSection;
  /** The section's summary for the CMS, composed from its own lead paragraphs ("" when it has none). */
  summary?: string;
  review_items: ReviewItem[];
}

export interface AppConfig {
  provider: string;
  provider_valid: boolean;
  dev_mode: boolean;
  dev_mode_label: string;
  spends_api_budget: boolean;
  /** Why a draft cannot run with this provider (e.g. no ANTHROPIC_API_KEY), or null. The API refuses such drafts. */
  provider_problem: string | null;
}

// ---- A draft run (POST /api/runs, GET /api/runs/{id}, GET /api/runs/{id}/events) ----

export type RunEventKind =
  | "run_started"
  | "source_started"
  | "source_finished"
  | "source_failed"
  | "piece_started"
  | "piece_finished"
  | "part_skipped"
  | "check_started"
  | "check_finished"
  | "run_finished"
  | "run_failed"
  | "sources_looking"
  | "sources_found"
  | "sources_search_unavailable"
  | "retrying"
  | "source_left_out";

/** One real step of a draft, as the pipeline reported it (common/run_events.py). */
export interface RunEvent {
  /** 1, 2, 3, ... within the run. */
  seq: number;
  kind: RunEventKind;
  label: string;
  detail: string | null;
  /** check_finished and run_finished only: review items per status. */
  counts: Record<Status, number> | null;
  /** UTC, ISO 8601 (shown to the user as EAT by friendlyTime). */
  at: string;
}

/** A run as the API holds it, in memory only: unknown (404) after the API restarts. */
export interface Run {
  run_id: string;
  report_type: ReportType;
  report_title: string;
  period: string;
  section: string;
  section_title: string;
  status: "queued" | "running" | "finished" | "failed";
  /** Only while queued: 1 is next in line. */
  position?: number | null;
  /** The saved review, once the run has finished. */
  review_id: number | null;
  /** As the review serializer computes it; null until the review exists. */
  is_dev_draft: boolean | null;
  dev_mode_label: string | null;
  events: RunEvent[];
  /** Only while running: the server's count of seconds since it started, and whether that is past the stuck limit. */
  elapsed_seconds?: number;
  stale?: boolean;
}

// ---- The overview (GET /api/sections) ----

export interface LatestRun {
  run_id: number;
  run_date: string;
  this_week: boolean;
  /** The run to resume: this week's for an unlabelled weekly run, always for a run labelled with a period. */
  current: boolean;
  decision: Decision | null;
  decided_at: string | null;
  progress: Review["progress"];
  counts: Record<Status, StatusCounts>;
  is_dev_draft: boolean;
  week_start: string | null;
  week_end: string | null;
  topic: string | null;
}

export interface SectionSummary {
  slug: string;
  title: string;
  available: boolean;
  needs_topic: boolean;
  /** Executive Summary: composed only once every other section of this report and period is approved. */
  requires_approved: boolean;
  /** False when drafting calls no LLM (no API budget, no API key needed, no draft slot). */
  uses_provider: boolean;
  /** Unavailable sections only: what blocks a draft, what would unblock it, and what is already built. */
  reason: string | null;
  unblock: string | null;
  built_parts: string[];
  /** The real issue's own headings for this section, verbatim. */
  subsections: string[];
  /** The real issue's charts for this section; the tool does not draw them. */
  charts: string[];
  steps: { title: string; body: string }[];
  latest: LatestRun | null;
}

/** A draft holding a drafting seat (running) or waiting for one (queued). It is not saved until it finishes. */
export interface Drafting {
  slug: string;
  /** `running` (holds a seat) or `queued`; absent on the older single `drafting` key, which is always running. */
  state?: "running" | "queued" | "failed";
  /** Only when `failed`: the run's one-line failure. A failed entry holds no seat and is not polled for. */
  reason?: string | null;
  /** 1 is next in the queue; null unless queued. */
  position?: number | null;
  /** The latest event a running draft reported, worded by `eventText` in lib/run.ts. */
  step?: { kind: RunEventKind; label: string; detail: string | null } | null;
  title: string;
  /** Which report the running draft is for; the same slug drafts in several report types. */
  report_type?: ReportType;
  period?: string;
  started_at: string;
  elapsed_seconds: number;
  /** Ran past `stale_after_seconds`: treated as stuck, and the next draft replaces it. */
  stale: boolean;
  stale_after_seconds: number;
  /** The running draft's run, whose page shows its steps; null for a draft the synchronous route runs. */
  run_id?: string | null;
}

export interface Overview {
  today: string;
  /** The longest-held seat alone: the older single key, kept for one release. Read `drafting_list`. */
  drafting: Drafting | null;
  /** Every draft running or queued, across every section and report (the API's `section` is `slug` here). */
  drafting_list?: Drafting[];
  /** The report these sections belong to, as the API normalized it. */
  report: {
    type: ReportType;
    title: string;
    period: string;
    kind: string | null;
    published_as: string;
    /** Weekly only: the Friday the period names ("Week ending 2026-10-02"), and the Friday to suggest. */
    week_ending?: string | null;
    suggested_week_ending?: string;
  };
  report_types: ReportTypeInfo[];
  companion_kinds: CompanionKind[];
  sections: SectionSummary[];
}

// -- Notable this week (backend/src/cytonn_weekly/notable/) ------------------------------------------------------

export type SuggestionKind = "streak" | "record" | "since" | "trailing_compare" | "threshold_cross" | "expected_range" | "pace" | "drift";
export type DismissReason = "not_relevant" | "already_covered" | "figures_look_wrong" | "other";

/** What the analyst did with a suggestion; null on the suggestion when nothing yet. */
export interface SuggestionDecision {
  decision: "selected" | "dismissed";
  /** The analyst's rewording, on a selected suggestion; the original headline is never changed. */
  edited_headline: string | null;
  dismiss_reason: DismissReason | null;
  decided_at: string;
}

/** A note to the analyst, built by code from history with the working that produced it. Never written into a draft. */
export interface Suggestion {
  id: string;
  kind: SuggestionKind;
  section: string;
  week_ending: string;
  headline: string;
  figures: { label: string; value: number; display: string; unit: string }[];
  working: { series: string; rule: string; window: string; points: { date: string; value: number; display: string }[] };
  /** `label` for a workbook-derived item reads "from the analyst workbook, not verified", for an invented one "invented demo item". */
  provenance: { kind: "published" | "approved_review" | "analyst_workbook" | "typed" | "demo"; label: string };
  /** 0 to 100. */
  rank: number;
  version: number;
  decision: SuggestionDecision | null;
}

/** GET /api/notable/{section}: the section's suggestions for the week, and how many checks could not run. */
export interface Notable {
  section: string;
  week_ending: string | null;
  suggestions: Suggestion[];
  failed_checks: number;
}
