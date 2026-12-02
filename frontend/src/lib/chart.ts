import { friendlyDate } from "./format";
import type { ChartBar, ChartBlock, ChartSeriesFile } from "./types";

/** The card's state in words (never by colour alone): what the analyst is looking at and why. */
export function chartState(block: ChartBlock): { key: "team" | "drawn" | "not_drawn" | "no_workbook"; label: string } {
  if (block.status === "no_workbook") return { key: "no_workbook", label: "No workbook for this week" };
  if (block.use_team_chart) return { key: "team", label: "Using the team's own chart" };
  if (block.status === "drawn") return { key: "drawn", label: "Drawn by the tool" };
  return { key: "not_drawn", label: "Not drawn" };
}

/**
 * One row of facts under the picture, in the order the analyst checks them. Only for a chart that was drawn: a stale or
 * rejected series still carries its last value and average, but presenting them as the chart's would read as this week's.
 */
export function chartFacts(block: ChartBlock): { label: string; value: string }[] {
  if (block.origin === "store") return storeFacts(block);
  if (block.origin === "reits") return reitFacts(block);
  if (block.status !== "drawn" || !block.last_value || !block.average || !block.window || !block.newest_date) return [];
  return [
    { label: "Points read", value: String(block.points) },
    { label: "Window", value: `${friendlyDate(block.window.first)} to ${friendlyDate(block.window.last)}` },
    { label: "Newest point", value: friendlyDate(block.newest_date) },
    { label: "Last value", value: block.last_value.display },
    { label: "Average", value: `${block.average.display}, ${block.average.count} points since ${friendlyDate(block.average.first)}` },
  ];
}

/** Facts of the REITs bar chart: the NSE summary it rests on and each REIT's two bars as printed. */
function reitFacts(block: ChartBlock): { label: string; value: string }[] {
  if (block.status !== "drawn" || !block.newest_date) return [];
  return [
    { label: "NSE summary", value: friendlyDate(block.newest_date) },
    ...(block.reit_bars ?? []).map((b) => ({ label: b.reit, value: `${b.inception_gain} since inception, ${b.ytd} year to date` })),
  ];
}

/** Facts of a chart drawn from the history store: the window, the newest date and each line's latest value. */
function storeFacts(block: ChartBlock): { label: string; value: string }[] {
  if (block.status !== "drawn" || !block.window || !block.newest_date) return [];
  const lines = block.lines ?? [];
  const bars = block.bars ?? [];
  if (bars.length > 0) {
    const last = bars[bars.length - 1];
    return [
      { label: "Bars", value: `${bars.length}, ${bars[0].label} to ${last.label}` },
      { label: "Latest change", value: `${last.label}: ${last.display} bps` },
      { label: "Newest point", value: friendlyDate(block.newest_date) },
      { label: "Points read", value: String(block.points) },
    ];
  }
  return [
    { label: "Points a line", value: String(block.window.points) },
    { label: "Window", value: `${friendlyDate(block.window.first)} to ${friendlyDate(block.window.last)}` },
    { label: "Newest point", value: friendlyDate(block.newest_date) },
    ...lines.filter((l) => l.latest).map((l) => ({ label: `Latest, ${l.subject}`, value: `${l.latest!.display} on ${friendlyDate(l.last!)}` })),
  ];
}

/** The line that says where the plotted history comes from (a drawn chart only). */
export function provenanceLine(block: ChartBlock): string {
  const s = block.source;
  if (block.status !== "drawn" || !s) return "";
  if (block.origin === "store" || block.origin === "history" || block.origin === "reits") return `${s.provenance[0].toUpperCase()}${s.provenance.slice(1)} (${s.name}).`;
  const where = `${s.workbook}, '${s.sheet}'${s.cells ? `!${s.cells}` : ""}`;
  return `${s.provenance[0].toUpperCase()}${s.provenance.slice(1)} (${where}).`;
}

/** The choice the analyst can make on a chart: the button's name, and what it does, in the card's own words. */
export function teamChartAction(block: ChartBlock): { label: string; help: string } {
  return block.use_team_chart
    ? {
        label: "Use the tool's chart again",
        help: "Takes back the choice: this chart's review items are unresolved again and you review the tool's chart as before.",
      }
    : {
        label: "Use the team's own chart",
        help: "Sets the tool's chart aside: its review items are accepted as not used, and the Word file keeps the placeholder for the team's own Excel chart.",
      };
}

/** The points the picture shows (from the window's first day), newest first, as the points table lists them. */
export function plottedPoints(series: ChartSeriesFile, windowFirst: string | null): { date: string; value: string; cell: string }[] {
  return (series.points ?? [])
    .filter(([date]) => !windowFirst || date >= windowFirst)
    .map(([date, , cell, display]) => ({ date, value: display, cell }))
    .reverse();
}

/** A store chart's points from the window's first day, newest first: one row per date with a value for each line ("" where a line has none). */
export function plottedLines(series: ChartSeriesFile, windowFirst: string | null): { subjects: string[]; rows: { date: string; values: string[] }[] } {
  const lines = series.lines ?? [];
  const byDate = new Map<string, string[]>();
  lines.forEach((line, i) => {
    for (const [date, , , display] of line.points) {
      if (windowFirst && date < windowFirst) continue;
      const row = byDate.get(date) ?? lines.map(() => "");
      row[i] = display;
      byDate.set(date, row);
    }
  });
  const rows = [...byDate.entries()].map(([date, values]) => ({ date, values })).sort((a, b) => (a.date < b.date ? 1 : -1));
  return { subjects: lines.map((l) => l.subject), rows };
}

/** A monthly-change chart's bars, newest first, as its points table lists them. */
export function plottedBars(series: ChartSeriesFile): ChartBar[] {
  return [...(series.bars ?? [])].reverse();
}

/**
 * What the card says when its picture or its points could not be read from the API (a changed or missing stored file).
 * `subject` carries its own verb: "The picture is", "The plotted points are".
 */
export function pictureProblem(status: number | null, subject: string): string {
  return status === 409
    ? `${subject} not shown: the stored file was changed after the draft, so it no longer matches what this review recorded. Draft the section again.`
    : `${subject} not available: the stored file is missing or the API could not be reached. Draft the section again.`;
}
