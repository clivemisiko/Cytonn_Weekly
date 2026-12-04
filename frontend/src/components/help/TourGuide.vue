<script setup lang="ts">
import { PhX } from "@phosphor-icons/vue";
import { computed, nextTick, onUnmounted, shallowRef, useTemplateRef, watch } from "vue";
import Button from "@/components/ui/Button.vue";
import { type Rect, type Side, type TourStep, clampStep, help, place, stepCount, stepsOnScreen } from "@/lib/help";
import { aidFor } from "@/lib/helptext";

const steps = shallowRef<TourStep[]>([]);
const rect = shallowRef<Rect | null>(null);
const pos = shallowRef<{ side: Side; top: number; left: number } | null>(null);
const tipEl = useTemplateRef<HTMLElement>("tipEl");

const index = computed(() => clampStep(help.step.value, steps.value.length));
const step = computed(() => steps.value[index.value] ?? null);
const counter = computed(() => stepCount(index.value, steps.value.length));
const last = computed(() => index.value >= steps.value.length - 1);

const reduced = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;
// A selector written in a step could be malformed; a tour must never throw on the page it is explaining.
function find(selector: string): Element | null {
  try {
    return document.querySelector(selector);
  } catch {
    return null;
  }
}

/** Resolve the steps that are on screen, then measure the one showing. `scroll` is false for a scroll or resize,
 *  where the element must not be moved again under the person. */
async function sync(scroll: boolean) {
  const key = help.tourKey.value;
  if (!key) {
    steps.value = [];
    rect.value = null;
    pos.value = null;
    return;
  }
  steps.value = stepsOnScreen(aidFor(key).tour, find);
  if (steps.value.length === 0) {
    help.endTour(); // nothing this tour points at is on screen; say nothing rather than point at nothing
    return;
  }
  const at = clampStep(help.step.value, steps.value.length);
  if (help.step.value !== at) help.step.value = at;
  const el = find(steps.value[at].anchor);
  if (!el) return;
  if (scroll) {
    el.scrollIntoView({ block: "center", inline: "nearest", behavior: reduced() ? "auto" : "smooth" });
    await new Promise((resolve) => setTimeout(resolve, reduced() ? 0 : 260));
  }
  const box = el.getBoundingClientRect();
  rect.value = { top: box.top, left: box.left, width: box.width, height: box.height };
  await nextTick();
  const tip = tipEl.value?.getBoundingClientRect();
  pos.value = place(
    rect.value,
    { width: tip?.width ?? 320, height: tip?.height ?? 180 },
    { width: window.innerWidth, height: window.innerHeight },
    steps.value[at].side,
  );
  if (scroll) tipEl.value?.focus();
}

const onViewChange = () => void sync(false);

watch(
  () => help.tourKey.value,
  (key) => {
    if (key) {
      window.addEventListener("scroll", onViewChange, true);
      window.addEventListener("resize", onViewChange);
    } else {
      window.removeEventListener("scroll", onViewChange, true);
      window.removeEventListener("resize", onViewChange);
    }
  },
);
watch([() => help.tourKey.value, () => help.step.value], () => void sync(true), { immediate: true });
onUnmounted(() => {
  window.removeEventListener("scroll", onViewChange, true);
  window.removeEventListener("resize", onViewChange);
});

const move = (by: number) => (help.step.value = clampStep(index.value + by, steps.value.length));
// Reached from script, never from the template: in a typed inline handler vue-tsc reads `help` as a ref.
const end = () => help.endTour();
const nextStep = () => (last.value ? end() : move(1));

const spotlight = computed(() =>
  rect.value
    ? {
        top: `${rect.value.top - 6}px`,
        left: `${rect.value.left - 6}px`,
        width: `${rect.value.width + 12}px`,
        height: `${rect.value.height + 12}px`,
      }
    : undefined,
);
const tipStyle = computed(() => (pos.value ? { top: `${pos.value.top}px`, left: `${pos.value.left}px` } : { top: "-9999px", left: "-9999px" }));
</script>

<template>
  <!-- The dim is one element's box-shadow, so the element the step points at stays lit while everything else is
       covered. The cover takes the clicks: the page cannot be changed half way through a tour. -->
  <div v-if="step" class="fixed inset-0 z-[60]" @click="end">
    <div
      v-if="rect"
      class="pointer-events-none absolute rounded-md ring-2 ring-ring shadow-[0_0_0_9999px_rgb(0_0_0_/_0.55)]"
      :class="!reduced() && 'transition-all duration-200 ease-out'"
      :style="spotlight"
      aria-hidden="true"
    />
    <div
      ref="tipEl"
      role="dialog"
      aria-labelledby="tour-title"
      aria-describedby="tour-body"
      tabindex="-1"
      class="absolute w-[min(21rem,calc(100vw-1rem))] rounded-lg border bg-card p-4 text-left shadow-lg outline-none"
      :style="tipStyle"
      @click.stop
      @keydown.esc="end"
    >
      <div class="flex items-start justify-between gap-3">
        <h2 id="tour-title" class="text-sm font-semibold tracking-tight text-foreground">{{ step.title }}</h2>
        <button
          type="button"
          class="-mt-1 -mr-1 grid size-7 shrink-0 place-items-center rounded-md text-muted-foreground outline-none hover:bg-muted hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring"
          aria-label="Close the tour"
          @click="end"
        >
          <PhX weight="bold" class="size-4" aria-hidden="true" />
        </button>
      </div>
      <p id="tour-body" class="mt-2 text-sm leading-relaxed text-muted-foreground">{{ step.body }}</p>
      <div class="mt-4 flex items-center justify-between gap-3">
        <p class="text-xs text-muted-foreground" aria-live="polite">{{ counter }}</p>
        <div class="flex items-center gap-2">
          <Button variant="outline" size="sm" :disabled="index === 0" @click="move(-1)">Previous</Button>
          <Button size="sm" @click="nextStep">{{ last ? "Done" : "Next" }}</Button>
        </div>
      </div>
    </div>
  </div>
</template>
