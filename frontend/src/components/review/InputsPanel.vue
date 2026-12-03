<script setup lang="ts">
import { PhTray } from "@phosphor-icons/vue";
import { computed, onMounted, onUnmounted, ref } from "vue";
import Button from "@/components/ui/Button.vue";
import Textarea from "@/components/ui/Textarea.vue";
import { FIELD } from "@/components/ui/button";
import * as api from "@/lib/api";
import { friendlyDate } from "@/lib/format";
import type { WeeklyInputs } from "@/lib/types";
import ChartSlot from "./ChartSlot.vue";
import InputSlot from "./InputSlot.vue";
import Notice from "./Notice.vue";

const WEEKDAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];
const weekdayOf = (iso: string) => WEEKDAYS[new Date(`${iso}T00:00:00Z`).getUTCDay()];

/**
 * "This week's inputs": the files the analysts send each Friday, uploaded here for one report week. Each file is checked
 * and read by the API before it is kept; this shows what was received, the date read from the file itself, and whether
 * that is this week. Nothing is derived here, and a refused upload shows the API's own reason.
 * The start screen keys this panel on the week, so a new week starts from empty state.
 */
const props = defineProps<{
  /** The Friday the report week ends on (ISO date). */
  week: string;
  /** The section on screen: only its own chart slots are listed. */
  section?: string;
  disabled?: boolean;
}>();
const emit = defineEmits<{
  /** Choose another week: the report on screen changes with it. */
  week: [weekEnding: string];
  /** After an upload, a removal or a fetch changed what is stored (the analyst inputs form re-reads its prefill). */
  change: [];
}>();

const status = ref<WeeklyInputs | null>(null);
const busy = ref(false);
const error = ref<string | null>(null);
// Files an upload refused, one line each (shown in the same box as `error`).
const refusedFiles = ref<string[]>([]);
const picked = ref(props.week);
const bidding = ref("");
const projection = ref("");
const previous = ref("");
const asAt = ref("");
const notFriday = computed(() =>
  picked.value && weekdayOf(picked.value) !== "Friday" ? `${friendlyDate(picked.value)} is a ${weekdayOf(picked.value)}. Cytonn Weekly reports are published for weeks ending on a Friday. Please select a valid Friday date.` : null,
);
const locked = computed(() => busy.value || !!props.disabled);
let live = true;
onUnmounted(() => (live = false));

function show(next: WeeklyInputs) {
  status.value = next;
  bidding.value = next.notes.bidding_range ?? "";
  projection.value = next.notes.inflation_projection ?? "";
  previous.value = next.notes.previous_issue ?? "";
  asAt.value = next.notes.as_at ?? "";
}

onMounted(() => {
  api
    .getInputs(props.week)
    .then((s) => live && show(s))
    .catch((err: Error) => live && (error.value = err.message));
});

/** Run one change against the API and show what it returns; a refusal is shown in the API's words. */
async function act(work: () => Promise<WeeklyInputs>) {
  busy.value = true;
  error.value = null;
  refusedFiles.value = [];
  try {
    show(await work());
    emit("change");
  } catch (err) {
    error.value = (err as Error).message;
  } finally {
    busy.value = false;
  }
}

const upload = (slot: string, files: File[]) =>
  act(async () => {
    let last: WeeklyInputs | null = null;
    const refused: string[] = [];
    for (const file of files) {
      try {
        last = await api.uploadInput(props.week, slot, file);
        status.value = last;
      } catch (err) {
        refused.push(`${file.name}: ${(err as Error).message}`);
      }
    }
    if (refused.length) setTimeout(() => (refusedFiles.value = refused), 0);
    return last ?? (await api.getInputs(props.week));
  });

const remove = (name: string) => act(() => api.removeInput(props.week, name));
// Each section shows only the slots its builder reads; the bulletin is read by both Fixed Income and Equities.
// Any other section sees every slot. The notes below belong to Fixed Income and Equities.
const SLOTS_READ: Record<string, string[]> = {
  fixed_income: ["fi_workbook", "cbk_bulletin", "nse_yield_curve"],
  equities: ["equities_workbook", "kcb_daily", "kcb_weekly", "cbk_bulletin"],
  digital_payments: ["dp_workbook"],
};
const dpOnly = computed(() => props.section === "digital_payments");
const slots = computed(() => {
  const read = props.section ? SLOTS_READ[props.section] : undefined;
  return (status.value?.slots ?? []).filter((s) => !read || read.includes(s.slug));
});
const charts = computed(() => (status.value?.charts ?? []).filter((c) => c.section === props.section));
// Bumped on each image change, so a replaced image's thumbnail is read again.
const chartVersion = ref(0);
const isDraggingBatch = ref(false);

function guessSlot(filename: string): string | null {
  const lower = filename.toLowerCase();
  if (lower.includes("fixed") || lower.includes("fi_") || (lower.includes("income") && lower.endsWith(".xlsx"))) {
    return "fi_workbook";
  }
  if (lower.includes("equit") || lower.includes("eq_")) {
    return "equities_workbook";
  }
  if (lower.includes("digital") || lower.includes("payment") || lower.includes("dp_")) {
    return "dp_workbook";
  }
  if (lower.includes("bulletin") || lower.includes("cbk")) {
    return "cbk_bulletin";
  }
  if (lower.includes("nse") || lower.includes("yield")) {
    return "nse_yield_curve";
  }
  if (lower.includes("daily")) {
    return "kcb_daily";
  }
  if (lower.includes("weekly") && lower.endsWith(".pdf")) {
    return "kcb_weekly";
  }
  return null;
}

async function handleBatchDrop(event: DragEvent) {
  isDraggingBatch.value = false;
  const files = Array.from(event.dataTransfer?.files ?? []);
  if (!files.length) return;

  const unassigned: string[] = [];
  for (const file of files) {
    const guessed = guessSlot(file.name);
    // only a slot the API lists for this week: a hidden one (KCB IB's weekly report) is never a drop target
    const slotSlug = guessed && status.value?.slots.some((s) => s.slug === guessed) ? guessed : null;
    if (slotSlug) {
      await upload(slotSlug, [file]);
    } else {
      unassigned.push(file.name);
    }
  }
  if (unassigned.length) {
    error.value = `Could not automatically determine the input slot for: ${unassigned.join(", ")}. Please use the individual "Choose file" buttons below for these files.`;
  }
}

const uploadChart = (key: string, file: File) =>
  act(async () => {
    const next = await api.uploadChart(props.week, key, file);
    chartVersion.value++;
    return next;
  });
const removeChart = (key: string) => act(() => api.removeChart(props.week, key));
const saveLeadIn = (key: string, text: string) => act(() => api.saveChartLeadIn(props.week, key, text));
const saveChartSource = (key: string, text: string) => act(() => api.saveChartSource(props.week, key, text));

function saveNote(key: "bidding_range" | "inflation_projection" | "previous_issue" | "as_at", value: string) {
  if ((status.value?.notes[key] ?? "") === value.trim()) return;
  void act(() => api.saveInputNotes(props.week, { [key]: value }));
}
</script>

<template>
  <section data-attention="inputs-panel" aria-labelledby="inputs-title" class="space-y-4 rounded-lg border bg-card p-4">
    <div class="flex flex-wrap items-end justify-between gap-x-6 gap-y-3 border-b pb-4">
      <div class="space-y-1">
        <h2 id="inputs-title" class="text-lg font-semibold">This week’s inputs</h2>
        <p class="max-w-[62ch] text-sm text-muted-foreground">
          The workbooks and reports the analysts send each Friday. Any section missing its required input file will be marked as unavailable in the draft to ensure data accuracy.
        </p>
      </div>
      <div data-attention="week-picker" class="space-y-1">
        <label for="week-ending" class="eyebrow block">Week ending (a Friday)</label>
        <div class="flex flex-wrap gap-2">
          <input
            id="week-ending"
            v-model="picked"
            type="date"
            :disabled="locked"
            :aria-invalid="notFriday ? true : undefined"
            :aria-describedby="notFriday ? 'week-ending-error' : undefined"
            :class="[FIELD, 'font-mono']"
          />
          <Button variant="outline" :disabled="locked || !picked || !!notFriday || picked === week" @click="emit('week', picked)">Show this week</Button>
        </div>
        <p v-if="notFriday" id="week-ending-error" role="alert" class="text-xs font-medium text-flag-fg">{{ notFriday }}</p>
      </div>
    </div>

    <Notice v-if="error" role="alert" data-problem class="font-medium">{{ error }}</Notice>
    <Notice v-if="refusedFiles.length" role="alert" data-problem class="font-medium">
      <p>{{ refusedFiles.length === 1 ? "This file was not added:" : `These ${refusedFiles.length} files were not added:` }}</p>
      <ul class="mt-1 list-disc space-y-1 pl-5">
        <li v-for="line in refusedFiles" :key="line">{{ line }}</li>
      </ul>
    </Notice>

    <p v-if="status === null && !error" class="text-sm text-muted-foreground" aria-busy="true">
      Reading what has been received for the week ending <span class="font-mono">{{ friendlyDate(week) }}</span>…
    </p>
    <template v-else-if="status">
      <p class="text-sm">
        Week ending <span class="font-mono font-semibold">{{ friendlyDate(status.week_ending) }}</span>: Monday
        <span class="font-mono">{{ friendlyDate(status.monday) }}</span> to Friday.
      </p>
      <Notice v-if="status.holiday_note" tone="warn" role="status" data-testid="holiday-note">{{ status.holiday_note }}</Notice>
      <details :open="!!status.holiday_note || undefined" class="text-sm">
        <summary class="cursor-pointer font-semibold">Figures as at a different day (optional)</summary>
        <div class="mt-2 space-y-1">
          <label for="as-at" class="eyebrow block">As-at date</label>
          <input
            id="as-at"
            v-model="asAt"
            type="date"
            :min="status.monday"
            :max="status.week_ending"
            :disabled="locked"
            :class="[FIELD, 'font-mono']"
            aria-describedby="as-at-hint"
            @change="saveNote('as_at', asAt)"
          />
          <p id="as-at-hint" class="text-xs text-muted-foreground">
            Prices, rates and the week-on-week moves are taken as at this day. Left empty, it is the last trading day of
            the week: the Friday, or the day before when the market was closed (currently
            <span class="font-mono">{{ friendlyDate(status.as_at) }}</span>, against
            <span class="font-mono">{{ friendlyDate(status.previous_as_at) }}</span> the week before).
          </p>
        </div>
      </details>

      <!-- Batch Dropzone for multiple files -->
      <div
        class="flex flex-col items-center justify-center gap-1.5 rounded-lg border-2 border-dashed p-4 text-center transition-colors"
        :class="isDraggingBatch ? 'border-primary bg-primary/5' : 'border-border/80 bg-muted/20 hover:border-border hover:bg-muted/30'"
        @dragover.prevent="isDraggingBatch = true"
        @dragleave.prevent="isDraggingBatch = false"
        @drop.prevent="handleBatchDrop"
      >
        <div class="flex items-center gap-2 text-sm font-medium text-foreground">
          <PhTray class="size-4 text-muted-foreground" aria-hidden="true" />
          <span>Quick Dropzone: Drag & drop multiple files at once</span>
        </div>
        <p class="text-xs text-muted-foreground">
          Drop workbooks (.xlsx), KCB reports, and CBK bulletins — they will be auto-sorted into their matching slots.
        </p>
      </div>

      <ul>
        <InputSlot
          v-for="slot in slots"
          :key="slot.slug"
          :entry="slot"
          :week="status.week_ending"
          :busy="locked"
          @upload="upload"
          @remove="remove"
        />
      </ul>

      <section v-if="charts.length" aria-labelledby="charts-title" class="space-y-2 border-t pt-4">
        <h3 id="charts-title" class="text-sm font-semibold">Charts (optional)</h3>
        <p class="text-xs text-muted-foreground">
          PNG or JPEG, up to {{ Math.round(status.chart_max_bytes / 1_048_576) }} MB each. An image added here goes into the
          Word file with the sentence above it. A chart with no image keeps its placeholder.
        </p>
        <ul>
          <ChartSlot
            v-for="chart in charts"
            :key="chart.key"
            :entry="chart"
            :week="status.week_ending"
            :busy="locked"
            :version="chartVersion"
            @upload="uploadChart"
            @remove="removeChart"
            @lead-in="saveLeadIn"
            @source="saveChartSource"
          />
        </ul>
      </section>

      <div v-if="!dpOnly" class="space-y-4 border-t pt-4">
        <div class="space-y-1">
          <label for="bidding-range" class="text-sm font-semibold">T-bond bidding range (the analysts’ recommendation)</label>
          <Textarea
            id="bidding-range"
            v-model="bidding"
            rows="3"
            maxlength="2000"
            :disabled="locked"
            placeholder="e.g. Our recommended bidding range for FXD1/2019/020 is 12.8% - 13.3%…"
            aria-describedby="bidding-range-hint"
            class="py-2"
            @blur="saveNote('bidding_range', bidding)"
          />
          <p id="bidding-range-hint" class="text-xs text-muted-foreground">
            Enter the analysts’ recommended bidding range. If left blank, the range will be flagged as pending in the draft.
          </p>
        </div>
        <div class="space-y-1">
          <label for="inflation-projection" class="text-sm font-semibold">Inflation projection (the analysts’ view for the month ahead)</label>
          <Textarea
            id="inflation-projection"
            v-model="projection"
            rows="3"
            maxlength="2000"
            :disabled="locked"
            placeholder="e.g. We expect inflation to remain within 7.2% - 7.5% in December 2026…"
            aria-describedby="inflation-projection-hint"
            class="py-2"
            @blur="saveNote('inflation_projection', projection)"
          />
          <p id="inflation-projection-hint" class="text-xs text-muted-foreground">
            Enter the analysts’ inflation projection for the week the report carries the inflation paragraph. If left blank, it will be flagged as pending in the draft.
          </p>
        </div>
        <div class="space-y-1">
          <label for="previous-issue" class="text-sm font-semibold">Previous issue (optional)</label>
          <input
            id="previous-issue"
            v-model="previous"
            type="text"
            autocomplete="off"
            :disabled="locked"
            placeholder="https://cytonnreport.com/research/…"
            aria-describedby="previous-issue-hint"
            :class="[FIELD, 'w-full']"
            @blur="saveNote('previous_issue', previous)"
          />
          <p id="previous-issue-hint" class="text-xs text-muted-foreground">
            Reference link for carried-forward content. If left blank, the most recent published report is used automatically. Carried text is flagged for your review.
          </p>
        </div>
      </div>
    </template>
  </section>
</template>
