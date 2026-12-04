import { ref, shallowRef } from "vue";

/** The pages that carry a job aid. The chat is two: the section chooser and one section's workspace. */
export type PageKey = "chat.picker" | "chat.section" | "mmf";

export type Side = "top" | "right" | "bottom" | "left";

export interface TourStep {
  id: string;
  /** A CSS selector for the element the step points at. A step whose element is not on screen is skipped, so one
   *  tour serves every section and every state of a page without a branch per section. */
  anchor: string;
  title: string;
  body: string;
  side?: Side;
}

/** One line of the panel's "What you can do here": the action, then how it is done. */
export interface AidAction {
  what: string;
  how: string;
}

export interface JobAid {
  key: PageKey;
  label: string;
  purpose: string;
  does: AidAction[];
  watch: string[];
  tour: readonly TourStep[];
}

export interface FieldHint {
  label: string;
  body: string;
}

/** Which job aid belongs to the screen on show. `inSection` is the shell's own "here" (a section is open). */
export function pageKey(path: string, inSection: boolean): PageKey | null {
  if (path === "/chat") return inSection ? "chat.section" : "chat.picker";
  if (path === "/mmf-ranking") return "mmf";
  return null;
}

/** An element counts as on screen when it has a box. A hidden or unmounted anchor has none, so its step is skipped. */
export const onScreen = (el: Element | null): boolean => !!el && el.getClientRects().length > 0;

export const stepsOnScreen = (steps: readonly TourStep[], find: (anchor: string) => Element | null): TourStep[] =>
  steps.filter((s) => onScreen(find(s.anchor)));

export const clampStep = (index: number, count: number): number => (count <= 0 ? 0 : Math.min(Math.max(index, 0), count - 1));

/** The footer's counter, as the design shows it: "1 of 6". Zero steps reads "0 of 0". */
export const stepCount = (index: number, count: number): string => `${count === 0 ? 0 : clampStep(index, count) + 1} of ${count}`;

export interface Rect {
  top: number;
  left: number;
  width: number;
  height: number;
}

export interface Box {
  width: number;
  height: number;
}

const GAP = 12; // between the highlighted element and the tooltip
const EDGE = 8; // the closest the tooltip comes to the window's edge

const fit = (value: number, span: number, within: number): number => Math.min(Math.max(value, EDGE), Math.max(EDGE, within - span - EDGE));

/**
 * Where the tooltip sits for one highlighted element: the side the step asks for when the tooltip fits there, else the
 * side with the most room. The result is always inside the window, so a step near an edge is never half off screen.
 */
export function place(target: Rect, tip: Box, view: Box, want: Side = "bottom"): { side: Side; top: number; left: number } {
  const room: Record<Side, number> = {
    top: target.top,
    bottom: view.height - (target.top + target.height),
    left: target.left,
    right: view.width - (target.left + target.width),
  };
  const needed = (s: Side) => (s === "top" || s === "bottom" ? tip.height : tip.width) + GAP;
  const sides: Side[] = ["bottom", "top", "right", "left"];
  const side: Side = room[want] >= needed(want) ? want : sides.reduce((best, s) => (room[s] - needed(s) > room[best] - needed(best) ? s : best), sides[0]);

  if (side === "top" || side === "bottom") {
    const top = side === "top" ? target.top - tip.height - GAP : target.top + target.height + GAP;
    return { side, top: fit(top, tip.height, view.height), left: fit(target.left + target.width / 2 - tip.width / 2, tip.width, view.width) };
  }
  const left = side === "left" ? target.left - tip.width - GAP : target.left + target.width + GAP;
  return { side, top: fit(target.top + target.height / 2 - tip.height / 2, tip.height, view.height), left: fit(left, tip.width, view.width) };
}

const tourKey = shallowRef<PageKey | null>(null);
const panelKey = shallowRef<PageKey | null>(null);
const step = ref(0);

/** The one job-aid store: which tour is running and where it is, and which help panel is open. Nothing is stored
 *  between visits, and no tour ever opens by itself: both are started by a button in the top bar. */
export const help = {
  tourKey,
  panelKey,
  step,
  startTour(key: PageKey) {
    panelKey.value = null;
    step.value = 0;
    tourKey.value = key;
  },
  endTour() {
    tourKey.value = null;
    step.value = 0;
  },
  openPanel(key: PageKey) {
    panelKey.value = key;
  },
  closePanel() {
    panelKey.value = null;
  },
};
