import { describe, expect, it } from "vitest";
import { parseMmfDay, parseMmfHistory } from "./mmfranking";

describe("parseMmfDay", () => {
  it("returns null for non-objects and objects without read", () => {
    expect(parseMmfDay(null)).toBeNull();
    expect(parseMmfDay("string")).toBeNull();
    expect(parseMmfDay({ rows: [] })).toBeNull();
  });

  it("parses a minimal day with no image and no rows", () => {
    const day = parseMmfDay({ day: "2026-12-03", image: null, read: false, rows: [], left_out: [], ignored: [], typed: [], unresolved: 0, new: 0, duplicates: [], kes: 0, usd: 0, fixes: {}, ranking: null, settings: {} });
    expect(day).not.toBeNull();
    expect(day!.day).toBe("2026-12-03");
    expect(day!.read).toBe(false);
    expect(day!.rows).toEqual([]);
    expect(day!.ranking).toBeNull();
  });

  it("parses rows with their groups and unresolved cells", () => {
    const day = parseMmfDay({
      day: "2026-12-03", image: { sha256: "abc", type: "png", size: 100, source: "Star" }, read: true,
      rows: [{ id: 0, name: "Fund A", currency: "KES", rate: "11.00", group: "keep", list_name: "Fund A", duplicate: false, unresolved: [] },
             { id: 1, name: "Fund B", currency: "USD", rate: "7.00", group: "usd", list_name: null, duplicate: false, unresolved: [] },
             { id: 2, name: "Fund C", currency: "KES", rate: null, group: "pending", list_name: null, duplicate: false, unresolved: ["rate"] }],
      left_out: [], ignored: [], typed: [], unresolved: 1, new: 0, duplicates: [], kes: 1, usd: 1, fixes: {}, ranking: null, settings: {}
    });
    expect(day!.rows).toHaveLength(3);
    expect(day!.rows[0].group).toBe("keep");
    expect(day!.rows[1].group).toBe("usd");
    expect(day!.rows[2].unresolved).toEqual(["rate"]);
    expect(day!.image!.source).toBe("Star");
  });

  it("parses the listed funds the page lacks, the ones said not to be in the paper, and how many are listed", () => {
    const day = parseMmfDay({
      day: "2026-12-03", image: null, read: true, rows: [], left_out: [], ignored: [], typed: [], unresolved: 0, new: 0, duplicates: [], kes: 0, usd: 0, fixes: {}, ranking: null,
      settings: { include: ["A", "B", "C"], include_usd: ["D"] },
      not_on_page: [{ fund: "B", currency: "KES" }, { fund: "D", currency: "USD" }],
      absent: [{ fund: "C", currency: "KES" }],
    });
    expect(day!.listed).toEqual({ KES: 3, USD: 1 });
    expect(day!.notOnPage).toEqual([{ fund: "B", currency: "KES" }, { fund: "D", currency: "USD" }]);
    expect(day!.absent).toEqual([{ fund: "C", currency: "KES" }]);
  });

  it("takes a day that carries none of them, as an older stored one does", () => {
    const day = parseMmfDay({ day: "2026-12-03", image: null, read: true, rows: [], left_out: [], ignored: [], typed: [], unresolved: 0, new: 0, duplicates: [], kes: 0, usd: 0, fixes: {}, ranking: null, settings: {} });
    expect(day!.notOnPage).toEqual([]);
    expect(day!.absent).toEqual([]);
    expect(day!.listed).toEqual({ KES: 0, USD: 0 });
  });

  it("parses a ranking summary", () => {
    const day = parseMmfDay({
      day: "2026-12-03", image: null, read: true, rows: [], left_out: [], ignored: [], typed: [], unresolved: 0, new: 0, duplicates: [], kes: 3, usd: 2, fixes: {},
      ranking: { published: "2026-12-03", source: "Star", shilling: 3, usd: 2, cytonn: "11.09%", generated_at: "2026-12-03T10:00:00Z", image_sha256: "abc" }, settings: {}
    });
    expect(day!.ranking).not.toBeNull();
    expect(day!.ranking!.cytonn).toBe("11.09%");
    expect(day!.ranking!.shilling).toBe(3);
  });
});

describe("parseMmfHistory", () => {
  it("returns an empty list for bad input", () => {
    expect(parseMmfHistory(null)).toEqual([]);
    expect(parseMmfHistory({ days: "bad" })).toEqual([]);
  });

  it("parses a list of days", () => {
    const history = parseMmfHistory({ days: [{ day: "2026-12-03", source: "Star", shilling: 3, usd: 2, cytonn: "11.09%" }] });
    expect(history).toHaveLength(1);
    expect(history[0].day).toBe("2026-12-03");
    expect(history[0].cytonn).toBe("11.09%");
  });
});
