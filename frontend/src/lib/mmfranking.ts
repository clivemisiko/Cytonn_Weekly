const isObject = (v: unknown): v is Record<string, unknown> => typeof v === "object" && v !== null && !Array.isArray(v);
const text = (v: unknown) => (typeof v === "string" ? v : "");
const num = (v: unknown) => (typeof v === "number" ? v : 0);
const list = (v: unknown): Record<string, unknown>[] => (Array.isArray(v) ? v.filter(isObject) : []);
const count = (v: unknown) => (Array.isArray(v) ? v.length : 0);

export type Currency = "KES" | "USD";
export interface MmfRow {
  id: number;
  name: string;
  currency: Currency | "";
  rate: string | null;
  group: "keep" | "new" | "new_usd" | "pending" | "usd";
  listName: string | null;
  duplicate: boolean;
  unresolved: string[];
}
export interface MmfFix {
  name?: string;
  currency?: Currency;
  rate?: string;
  ignore?: boolean;
}
export interface MmfTyped {
  fund: string;
  rate: string;
  currency: Currency;
}
export interface MmfRanking {
  published: string;
  source: string;
  shilling: number;
  usd: number;
  cytonn: string | null;
  generated_at: string;
}
export interface MmfImage {
  sha256: string;
  type: string;
  size: number;
  source: string;
}
/** A fund the list names that the day's page does not carry, or that the analyst says the paper did not print. */
export interface MmfMissing {
  fund: string;
  currency: Currency;
}
export interface MmfDay {
  day: string;
  image: MmfImage | null;
  read: boolean;
  rows: MmfRow[];
  leftOut: { id: number; name: string; why: string; currency: Currency | "" }[];
  ignored: { id: number; name: string }[];
  typed: MmfTyped[];
  unresolved: number;
  newCount: number;
  duplicates: string[];
  kes: number;
  usd: number;
  fixes: Record<string, MmfFix>;
  notOnPage: MmfMissing[];
  absent: MmfMissing[];
  listed: { KES: number; USD: number };
  ranking: MmfRanking | null;
}
export interface MmfHistoryEntry {
  day: string;
  source: string;
  shilling: number;
  usd: number;
  cytonn: string | null;
}

/** Parse the API's answer for a single day, checked whole. */
export function parseMmfDay(data: unknown): MmfDay | null {
  if (!isObject(data) || typeof data.read !== "boolean") return null;
  const img = isObject(data.image) && typeof data.image.sha256 === "string"
    ? { sha256: data.image.sha256, type: text(data.image.type), size: num(data.image.size), source: text(data.image.source) }
    : null;
  const rows: MmfRow[] = list(data.rows).map((r) => ({
    id: num(r.id),
    name: text(r.name),
    currency: r.currency === "KES" || r.currency === "USD" ? r.currency : "",
    rate: typeof r.rate === "string" ? r.rate : null,
    group: (["keep", "new", "new_usd", "pending", "usd"].includes(text(r.group)) ? text(r.group) : "pending") as MmfRow["group"],
    listName: typeof r.list_name === "string" ? r.list_name : null,
    duplicate: !!r.duplicate,
    unresolved: Array.isArray(r.unresolved) ? r.unresolved.filter((s: unknown): s is string => typeof s === "string") : [],
  }));
  const ranking = isObject(data.ranking)
    ? { published: text(data.ranking.published), source: text(data.ranking.source), shilling: num(data.ranking.shilling), usd: num(data.ranking.usd), cytonn: typeof data.ranking.cytonn === "string" ? data.ranking.cytonn : null, generated_at: text(data.ranking.generated_at) }
    : null;
  return {
    day: text(data.day),
    image: img,
    read: data.read as boolean,
    rows,
    leftOut: list(data.left_out).map((r) => ({ id: num(r.id), name: text(r.name), why: text(r.why), currency: r.currency === "KES" || r.currency === "USD" ? r.currency : "" })),
    ignored: list(data.ignored).map((r) => ({ id: num(r.id), name: text(r.name) })),
    typed: list(data.typed).map((t) => ({ fund: text(t.fund), rate: text(t.rate), currency: t.currency === "USD" ? "USD" : "KES" })),
    listed: isObject(data.settings) ? { KES: count(data.settings.include), USD: count(data.settings.include_usd) } : { KES: 0, USD: 0 },
    notOnPage: list(data.not_on_page).map((m) => ({ fund: text(m.fund), currency: m.currency === "USD" ? "USD" : "KES" }) as MmfMissing),
    absent: list(data.absent).map((m) => ({ fund: text(m.fund), currency: m.currency === "USD" ? "USD" : "KES" }) as MmfMissing),
    unresolved: num(data.unresolved),
    newCount: num(data.new),
    duplicates: Array.isArray(data.duplicates) ? data.duplicates.filter((s: unknown): s is string => typeof s === "string") : [],
    kes: num(data.kes),
    usd: num(data.usd),
    fixes: isObject(data.fixes) ? Object.fromEntries(Object.entries(data.fixes).map(([k, v]) => [k, isObject(v) ? v as MmfFix : {}])) : {},
    ranking,
  };
}

export function parseMmfHistory(data: unknown): MmfHistoryEntry[] {
  if (!isObject(data) || !Array.isArray(data.days)) return [];
  return list(data.days).map((d) => ({
    day: text(d.day),
    source: text(d.source),
    shilling: num(d.shilling),
    usd: num(d.usd),
    cytonn: typeof d.cytonn === "string" ? d.cytonn : null,
  }));
}
