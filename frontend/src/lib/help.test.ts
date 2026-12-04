import { describe, expect, it } from "vitest";
import { type TourStep, clampStep, pageKey, place, stepCount, stepsOnScreen } from "./help";
import { FIELD_HINTS, JOB_AIDS, aidFor, hintFor } from "./helptext";

const step = (id: string, anchor: string): TourStep => ({ id, anchor, title: id, body: id });

describe("which job aid a screen gets", () => {
  it("tells the chat's chooser from one open section", () => {
    expect(pageKey("/chat", false)).toBe("chat.picker");
    expect(pageKey("/chat", true)).toBe("chat.section");
  });

  it("gives the ranking page its own aid and every other route none", () => {
    expect(pageKey("/mmf-ranking", false)).toBe("mmf");
    for (const path of ["/", "/previous", "/overview", "/runs/3", "/admin", "/nope"]) expect(pageKey(path, false)).toBeNull();
  });
});

describe("the steps a tour shows", () => {
  const steps = [step("a", "#a"), step("b", "#b"), step("c", "#c"), step("d", "#d")];
  const box = { getClientRects: () => [{}] } as unknown as Element;
  const hidden = { getClientRects: () => [] } as unknown as Element;

  it("leaves out a step the page is not showing, whether it is hidden or not there at all", () => {
    const found: Record<string, Element | null> = { "#a": box, "#b": hidden, "#c": null, "#d": box };
    expect(stepsOnScreen(steps, (s) => found[s]).map((s) => s.id)).toEqual(["a", "d"]);
  });

  it("counts from what is left, not from what was written", () => {
    expect(stepCount(0, 2)).toBe("1 of 2");
    expect(stepCount(1, 2)).toBe("2 of 2");
  });

  it("says nothing of a step that is not there", () => {
    expect(stepCount(0, 0)).toBe("0 of 0");
    expect(stepsOnScreen(steps, () => null)).toEqual([]);
  });

  it("keeps the place in range when steps appear or go away", () => {
    expect(clampStep(5, 3)).toBe(2);
    expect(clampStep(-1, 3)).toBe(0);
    expect(clampStep(1, 0)).toBe(0);
    expect(stepCount(9, 3)).toBe("3 of 3");
  });
});

describe("where the tooltip sits", () => {
  const view = { width: 1000, height: 800 };
  const tip = { width: 320, height: 180 };

  it("takes the side the step asks for when it fits", () => {
    const at = place({ top: 300, left: 400, width: 100, height: 40 }, tip, view, "bottom");
    expect(at.side).toBe("bottom");
    expect(at.top).toBe(352);
  });

  it("moves to the side with room when the asked-for one has none", () => {
    expect(place({ top: 700, left: 400, width: 100, height: 40 }, tip, view, "bottom").side).toBe("top");
    expect(place({ top: 300, left: 900, width: 80, height: 40 }, tip, view, "right").side).toBe("left");
  });

  it("never leaves the window, whichever corner the element is in", () => {
    for (const target of [
      { top: 0, left: 0, width: 20, height: 20 },
      { top: 790, left: 980, width: 20, height: 20 },
      { top: 400, left: 0, width: 4, height: 4 },
    ]) {
      const at = place(target, tip, view);
      expect(at.left).toBeGreaterThanOrEqual(8);
      expect(at.top).toBeGreaterThanOrEqual(8);
      expect(at.left + tip.width).toBeLessThanOrEqual(view.width - 8);
      expect(at.top + tip.height).toBeLessThanOrEqual(view.height - 8);
    }
  });
});

describe("the job aids themselves", () => {
  const aids = Object.values(JOB_AIDS);

  it("names itself by the key it is filed under", () => {
    for (const [key, aid] of Object.entries(JOB_AIDS)) expect(aid.key).toBe(key);
    expect(aidFor("mmf").label).toBe("MMF Daily Ranking");
  });

  it("gives every page something to read and something to walk through", () => {
    for (const aid of aids) {
      expect(aid.purpose.length).toBeGreaterThan(20);
      expect(aid.does.length).toBeGreaterThan(0);
      expect(aid.watch.length).toBeGreaterThan(0);
      expect(aid.tour.length).toBeGreaterThan(0);
    }
  });

  it("writes each step once, with an anchor and words of its own", () => {
    for (const aid of aids) {
      const ids = aid.tour.map((s) => s.id);
      expect(new Set(ids).size).toBe(ids.length);
      const anchors = aid.tour.map((s) => s.anchor);
      expect(new Set(anchors).size).toBe(anchors.length);
      for (const s of aid.tour) {
        expect(s.anchor.trim()).not.toBe("");
        expect(s.title.trim()).not.toBe("");
        expect(s.body.trim().length).toBeGreaterThan(20);
      }
    }
  });

  it("writes anchors in the shapes the pages carry", () => {
    // Vitest runs in node, so the selector is checked by shape, not by a browser: an id, an attribute, or a tag
    // with one. Anything else is a typo, because the pages carry nothing else for a tour to hold on to.
    for (const aid of aids) {
      for (const s of aid.tour) {
        expect(s.anchor, `${aid.key}/${s.id}`).toMatch(/^(#[\w-]+|[a-z]+)?(\[[^\]]+\])*$/);
        expect(s.anchor.split("[").length, `${aid.key}/${s.id}`).toBe(s.anchor.split("]").length);
      }
    }
  });

  it("answers every field hint it is asked for, and nothing else", () => {
    for (const [name, hint] of Object.entries(FIELD_HINTS)) {
      expect(hintFor(name)).toBe(hint);
      expect(hint.label.trim()).not.toBe("");
      expect(hint.body.trim().length).toBeGreaterThan(20);
    }
    expect(hintFor("not-a-field")).toBeNull();
  });
});
