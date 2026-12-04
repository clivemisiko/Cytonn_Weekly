<script setup lang="ts">
import { PhArrowClockwise, PhDownloadSimple, PhEye, PhFile, PhPlus, PhTrash, PhUpload, PhWarning, PhX } from "@phosphor-icons/vue";
import { computed, onMounted, ref, watch } from "vue";
import FieldHint from "@/components/help/FieldHint.vue";
import { decideFund, deleteMmfDay, generateMmfPdf, getMmfDay, getMmfHistory, mmfImageUrl, mmfPdfUrl, putMmfEdits, readMmfSnip, uploadMmfSnip } from "@/lib/api";
import type { MmfDay, MmfFix, MmfHistoryEntry, MmfRow, MmfTyped } from "@/lib/mmfranking";
import { parseMmfDay, parseMmfHistory } from "@/lib/mmfranking";

// --- state ---
const history = ref<MmfHistoryEntry[]>([]);
const selectedDay = ref(new Date().toISOString().slice(0, 10));
const day = ref<MmfDay | null>(null);
const source = ref("");
const busy = ref<string | null>(null);
const error = ref<string | null>(null);

// Typed funds (the ones beside the snip, not on it)
const typedDraft = ref<MmfTyped[]>([]);
const showTyped = ref(false);

// --- helpers ---
const today = new Date().toISOString().slice(0, 10);
const fmtDay = (iso: string) => {
  const [y, m, d] = iso.split("-");
  const months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  return `${parseInt(d)} ${months[parseInt(m) - 1]} ${y}`;
};

const hasImage = computed(() => !!day.value?.image);
const hasRead = computed(() => !!day.value?.read);
const hasRanking = computed(() => !!day.value?.ranking);
const canGenerate = computed(() => hasRead.value && day.value && day.value.unresolved === 0 && day.value.newCount === 0 && day.value.duplicates.length === 0);

// Collect inline fixes from the rows table
const inlineFixes = ref<Record<string, MmfFix>>({});

async function loadHistory() {
  const data = await getMmfHistory();
  history.value = parseMmfHistory(data);
}

async function loadDay() {
  error.value = null;
  const data = await getMmfDay(selectedDay.value).catch(() => null);
  if (data) {
    day.value = parseMmfDay(data);
    if (day.value) {
      inlineFixes.value = { ...day.value.fixes };
      typedDraft.value = day.value.typed.map((t) => ({ ...t }));
    }
  } else {
    day.value = null;
  }
}

async function upload(event: Event) {
  const input = event.target as HTMLInputElement;
  const file = input.files?.[0];
  if (!file) return;
  busy.value = "Uploading...";
  error.value = null;
  try {
    const data = await uploadMmfSnip(selectedDay.value, file, source.value);
    day.value = parseMmfDay(data);
    if (day.value) inlineFixes.value = {};
    await loadHistory();
  } catch (e: unknown) {
    error.value = e instanceof Error ? e.message : "Upload failed";
  } finally {
    busy.value = null;
    input.value = "";
  }
}

async function readSnip() {
  busy.value = "Reading the snip (this takes about a minute)...";
  error.value = null;
  try {
    const data = await readMmfSnip(selectedDay.value);
    day.value = parseMmfDay(data);
    if (day.value) {
      inlineFixes.value = { ...day.value.fixes };
      typedDraft.value = day.value.typed.map((t) => ({ ...t }));
    }
  } catch (e: unknown) {
    error.value = e instanceof Error ? e.message : "Reading failed";
  } finally {
    busy.value = null;
  }
}

/** The answer for a fund the page carries that is not on the list, written to the list of its own currency. */
async function decideRow(row: MmfRow, decision: "include" | "exclude") {
  if (busy.value) return;
  busy.value = decision === "include" ? "Putting the fund on the list..." : "Leaving the fund out...";
  error.value = null;
  try {
    await decideFund(row.listName || row.name, decision, row.currency === "USD" ? "USD" : "KES");
    await loadDay();
  } catch (e: unknown) {
    error.value = e instanceof Error ? e.message : "The fund could not be decided";
  } finally {
    busy.value = null;
  }
}

async function saveEdits() {
  busy.value = "Saving corrections...";
  error.value = null;
  try {
    const data = await putMmfEdits(selectedDay.value, { fixes: inlineFixes.value, typed: typedDraft.value });
    day.value = parseMmfDay(data);
    if (day.value) {
      inlineFixes.value = { ...day.value.fixes };
      typedDraft.value = day.value.typed.map((t) => ({ ...t }));
    }
  } catch (e: unknown) {
    error.value = e instanceof Error ? e.message : "Save failed";
  } finally {
    busy.value = null;
  }
}

async function generate() {
  busy.value = "Generating the PDF...";
  error.value = null;
  try {
    const data = await generateMmfPdf(selectedDay.value);
    day.value = parseMmfDay(data);
    await loadHistory();
  } catch (e: unknown) {
    error.value = e instanceof Error ? e.message : "Generation failed";
  } finally {
    busy.value = null;
  }
}

async function removeDay() {
  if (!confirm(`Delete the snip and ranking for ${fmtDay(selectedDay.value)}?`)) return;
  busy.value = "Deleting...";
  error.value = null;
  try {
    await deleteMmfDay(selectedDay.value);
    day.value = null;
    await loadHistory();
  } catch (e: unknown) {
    error.value = e instanceof Error ? e.message : "Delete failed";
  } finally {
    busy.value = null;
  }
}

function setFix(id: number, field: string, value: string | boolean) {
  const key = String(id);
  if (!inlineFixes.value[key]) inlineFixes.value[key] = {};
  (inlineFixes.value[key] as Record<string, unknown>)[field] = value;
}

function addTyped() {
  typedDraft.value.push({ fund: "", rate: "", currency: "KES" });
}

function removeTyped(i: number) {
  typedDraft.value.splice(i, 1);
}

onMounted(async () => {
  await loadHistory();
  await loadDay();
});

watch(selectedDay, loadDay);
</script>

<template>
  <div class="mx-auto max-w-5xl space-y-6 p-4 sm:p-6 lg:p-8">
    <header class="space-y-1">
      <h1 class="text-2xl font-bold tracking-tight text-foreground">MMF Daily Ranking</h1>
      <p class="text-sm text-muted-foreground">Upload a newspaper's fund table, check the reading, and get the one-page PDF.</p>
    </header>

    <!-- Day picker and source -->
    <div class="flex flex-wrap items-end gap-3">
      <label class="space-y-1" data-tour="mmf-day">
        <span class="text-xs font-medium text-muted-foreground">Date</span>
        <input v-model="selectedDay" type="date" :max="today" class="block rounded-md border bg-background px-3 py-1.5 text-sm shadow-sm focus:outline-none focus:ring-2 focus:ring-ring" />
      </label>
      <div class="space-y-1" data-tour="mmf-source">
        <span class="flex items-center gap-1.5">
          <label for="mmf-source" class="text-xs font-medium text-muted-foreground">Newspaper</label>
          <FieldHint name="mmf-source" />
        </span>
        <input id="mmf-source" v-model="source" type="text" maxlength="60" placeholder="e.g. The Star" class="block w-48 rounded-md border bg-background px-3 py-1.5 text-sm shadow-sm focus:outline-none focus:ring-2 focus:ring-ring" />
      </div>
      <label data-tour="mmf-upload" class="inline-flex cursor-pointer items-center gap-2 rounded-md bg-primary px-4 py-2 text-sm font-semibold text-primary-foreground shadow-sm transition-colors hover:bg-primary/90 focus-within:ring-2 focus-within:ring-ring">
        <PhUpload weight="bold" class="size-4" aria-hidden="true" />
        Upload snip
        <input type="file" accept="image/png,image/jpeg" class="sr-only" @change="upload" />
      </label>
      <span class="mb-2.5"><FieldHint name="mmf-upload" /></span>
    </div>

    <!-- Busy / error -->
    <div v-if="busy" class="flex items-center gap-2 rounded-md border border-blue-200 bg-blue-50 px-4 py-2 text-sm text-blue-800 dark:border-blue-800 dark:bg-blue-950 dark:text-blue-200">
      <PhArrowClockwise weight="bold" class="size-4 animate-spin" aria-hidden="true" />
      {{ busy }}
    </div>
    <div v-if="error" class="flex items-center gap-2 rounded-md border border-destructive/30 bg-destructive/5 px-4 py-2 text-sm text-destructive">
      <PhWarning weight="bold" class="size-4" aria-hidden="true" />
      {{ error }}
    </div>

    <!-- The day's state -->
    <template v-if="day">
      <!-- Image preview -->
      <section v-if="hasImage" data-tour="mmf-snip" class="space-y-3 rounded-lg border bg-card p-4 shadow-sm">
        <div class="flex items-center justify-between">
          <h2 class="text-sm font-semibold text-foreground">Uploaded snip</h2>
          <div class="flex gap-2">
            <button v-if="!hasRead" type="button" class="inline-flex items-center gap-1.5 rounded-md bg-primary px-3 py-1.5 text-xs font-semibold text-primary-foreground shadow-sm hover:bg-primary/90" :disabled="!!busy" @click="readSnip">
              <PhEye weight="bold" class="size-3.5" aria-hidden="true" /> Read snip
            </button>
            <button type="button" class="inline-flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-xs font-medium text-muted-foreground hover:bg-muted" :disabled="!!busy" @click="removeDay">
              <PhTrash weight="bold" class="size-3.5" aria-hidden="true" /> Delete
            </button>
          </div>
        </div>
        <p v-if="day.image?.source" class="text-xs text-muted-foreground">Source: {{ day.image.source }}</p>
        <img :src="mmfImageUrl(selectedDay, day.image!.sha256)" alt="Uploaded newspaper snip" class="max-h-96 rounded border object-contain" />
      </section>

      <!-- Read results: the rows table -->
      <section v-if="hasRead" data-tour="mmf-rows" class="space-y-3 rounded-lg border bg-card p-4 shadow-sm">
        <div class="flex items-center justify-between">
          <h2 class="text-sm font-semibold text-foreground">Fund rows ({{ day.kes }} KES, {{ day.usd }} USD)</h2>
          <div class="flex gap-2">
            <button type="button" class="inline-flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-xs font-medium text-foreground hover:bg-muted" :disabled="!!busy" @click="saveEdits">Save corrections</button>
            <button v-if="canGenerate" type="button" class="inline-flex items-center gap-1.5 rounded-md bg-primary px-3 py-1.5 text-xs font-semibold text-primary-foreground shadow-sm hover:bg-primary/90" :disabled="!!busy" @click="generate">
              <PhFile weight="bold" class="size-3.5" aria-hidden="true" /> Generate PDF
            </button>
          </div>
        </div>

        <!-- Warnings -->
        <ul v-if="day.unresolved || day.newCount || day.duplicates.length" class="space-y-1 text-xs">
          <li v-if="day.unresolved" class="text-amber-600 dark:text-amber-400">{{ day.unresolved }} row{{ day.unresolved !== 1 ? "s" : "" }} have a cell that could not be read. Type it or ignore the row.</li>
          <li v-if="day.newCount" class="text-amber-600 dark:text-amber-400">{{ day.newCount }} fund{{ day.newCount !== 1 ? "s" : "" }} not on the list must be decided: include or leave out.</li>
          <li v-if="day.duplicates.length" class="text-red-600 dark:text-red-400">{{ day.duplicates.join(", ") }} appear{{ day.duplicates.length === 1 ? "s" : "" }} more than once. Ignore the extra rows.</li>
        </ul>

        <!-- Rows table -->
        <div class="overflow-x-auto">
          <table class="w-full text-sm">
            <thead>
              <tr class="border-b text-left text-xs font-medium text-muted-foreground">
                <th class="px-2 py-1.5">#</th>
                <th class="px-2 py-1.5">Fund</th>
                <th class="px-2 py-1.5">Currency</th>
                <th class="px-2 py-1.5">Rate</th>
                <th class="px-2 py-1.5">Status</th>
                <th class="px-2 py-1.5">Ignore</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="row in day.rows" :key="row.id" class="border-b last:border-0" :class="[row.duplicate && 'bg-red-50 dark:bg-red-950/30', (row.group === 'new' || row.group === 'new_usd') && 'bg-amber-50 dark:bg-amber-950/30']">
                <td class="px-2 py-1.5 text-muted-foreground">{{ row.id }}</td>
                <td class="px-2 py-1.5">
                  <input v-if="row.unresolved.includes('name')" type="text" :value="inlineFixes[String(row.id)]?.name ?? row.name" class="w-full rounded border bg-background px-1.5 py-0.5 text-sm" @input="(e) => setFix(row.id, 'name', (e.target as HTMLInputElement).value)" />
                  <span v-else>{{ row.listName || row.name }}</span>
                </td>
                <td class="px-2 py-1.5">
                  <select v-if="row.unresolved.includes('currency') || !row.currency" :value="inlineFixes[String(row.id)]?.currency ?? row.currency" class="rounded border bg-background px-1 py-0.5 text-sm" @change="(e) => setFix(row.id, 'currency', (e.target as HTMLSelectElement).value)">
                    <option value="">?</option>
                    <option value="KES">KES</option>
                    <option value="USD">USD</option>
                  </select>
                  <span v-else>{{ row.currency }}</span>
                </td>
                <td class="px-2 py-1.5">
                  <input v-if="row.unresolved.includes('rate') || !row.rate" type="text" :value="inlineFixes[String(row.id)]?.rate ?? row.rate ?? ''" placeholder="%" class="w-20 rounded border bg-background px-1.5 py-0.5 text-sm" @input="(e) => setFix(row.id, 'rate', (e.target as HTMLInputElement).value)" />
                  <span v-else>{{ row.rate }}%</span>
                </td>
                <td class="px-2 py-1.5">
                  <span v-if="row.group === 'keep'" class="text-xs text-green-600 dark:text-green-400">on list</span>
                  <span v-else-if="row.group === 'usd'" class="text-xs text-blue-600 dark:text-blue-400">USD</span>
                  <span v-else-if="row.group === 'new' || row.group === 'new_usd'" class="flex flex-wrap items-center gap-1.5">
                    <span class="text-xs text-amber-600 dark:text-amber-400">not on the {{ row.currency === "USD" ? "USD" : "shilling" }} list</span>
                    <button type="button" class="rounded border px-1.5 py-0.5 text-xs font-medium text-foreground hover:bg-muted" :disabled="!!busy" @click="decideRow(row, 'include')">Put on the list</button>
                    <button type="button" class="rounded border px-1.5 py-0.5 text-xs font-medium text-muted-foreground hover:bg-muted" :disabled="!!busy" @click="decideRow(row, 'exclude')">Leave out</button>
                  </span>
                  <span v-else class="text-xs text-muted-foreground">pending</span>
                </td>
                <td class="px-2 py-1.5 text-center">
                  <input type="checkbox" :checked="!!inlineFixes[String(row.id)]?.ignore" @change="(e) => setFix(row.id, 'ignore', (e.target as HTMLInputElement).checked)" />
                </td>
              </tr>
            </tbody>
          </table>
        </div>

        <!-- Left out / ignored -->
        <details v-if="day.leftOut.length || day.ignored.length" class="text-xs text-muted-foreground">
          <summary class="cursor-pointer">{{ day.leftOut.length + day.ignored.length }} row{{ day.leftOut.length + day.ignored.length !== 1 ? "s" : "" }} left out or ignored</summary>
          <ul class="mt-1 space-y-0.5 pl-4">
            <li v-for="r in day.leftOut" :key="'lo-' + r.id">{{ r.name }} ({{ r.why }})</li>
            <li v-for="r in day.ignored" :key="'ig-' + r.id">{{ r.name }} (ignored)</li>
          </ul>
        </details>

        <!-- Typed funds -->
        <div class="space-y-2">
          <button type="button" class="inline-flex items-center gap-1.5 text-xs font-medium text-primary hover:underline" @click="showTyped = !showTyped">
            <PhPlus weight="bold" class="size-3" aria-hidden="true" /> {{ showTyped ? "Hide" : "Add" }} funds not on the snip
          </button>
          <div v-if="showTyped" class="space-y-2 rounded border p-3">
            <div v-for="(t, i) in typedDraft" :key="i" class="flex items-center gap-2">
              <input v-model="t.fund" type="text" placeholder="Fund name" class="flex-1 rounded border bg-background px-2 py-1 text-sm" />
              <input v-model="t.rate" type="text" placeholder="Rate %" class="w-20 rounded border bg-background px-2 py-1 text-sm" />
              <select v-model="t.currency" class="rounded border bg-background px-1 py-1 text-sm">
                <option value="KES">KES</option>
                <option value="USD">USD</option>
              </select>
              <button type="button" class="text-muted-foreground hover:text-destructive" @click="removeTyped(i)"><PhX weight="bold" class="size-4" /></button>
            </div>
            <button type="button" class="text-xs text-primary hover:underline" @click="addTyped">+ Add another</button>
          </div>
        </div>
      </section>

      <!-- Ranking / PDF -->
      <section v-if="hasRanking" data-tour="mmf-pdf" class="space-y-3 rounded-lg border bg-card p-4 shadow-sm">
        <div class="flex items-center justify-between">
          <h2 class="text-sm font-semibold text-foreground">Ranking PDF</h2>
          <div class="flex gap-2">
            <a :href="mmfPdfUrl(selectedDay)" target="_blank" rel="noopener" class="inline-flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-xs font-medium text-foreground hover:bg-muted">
              <PhEye weight="bold" class="size-3.5" aria-hidden="true" /> View
            </a>
            <a :href="mmfPdfUrl(selectedDay) + '?download=true'" class="inline-flex items-center gap-1.5 rounded-md bg-primary px-3 py-1.5 text-xs font-semibold text-primary-foreground shadow-sm hover:bg-primary/90">
              <PhDownloadSimple weight="bold" class="size-3.5" aria-hidden="true" /> Download
            </a>
          </div>
        </div>
        <div class="grid grid-cols-2 gap-4 sm:grid-cols-4">
          <div>
            <p class="text-xs text-muted-foreground">KES funds</p>
            <p class="text-lg font-bold">{{ day.ranking!.shilling }}</p>
          </div>
          <div>
            <p class="text-xs text-muted-foreground">USD funds</p>
            <p class="text-lg font-bold">{{ day.ranking!.usd }}</p>
          </div>
          <div>
            <p class="text-xs text-muted-foreground">Cytonn rate</p>
            <p class="text-lg font-bold text-primary">{{ day.ranking!.cytonn ?? "n/a" }}</p>
          </div>
          <div>
            <p class="text-xs text-muted-foreground">Source</p>
            <p class="text-sm font-medium">{{ day.ranking!.source || "not set" }}</p>
          </div>
        </div>
      </section>
    </template>

    <!-- No data for this day -->
    <p v-else-if="!busy" class="text-sm text-muted-foreground">No snip uploaded for {{ fmtDay(selectedDay) }}. Upload a newspaper's fund table to start.</p>

    <!-- History -->
    <section v-if="history.length" data-tour="mmf-history" class="space-y-3">
      <h2 class="text-sm font-semibold text-foreground">History</h2>
      <div class="overflow-x-auto rounded-lg border bg-card shadow-sm">
        <table class="w-full text-sm">
          <thead>
            <tr class="border-b text-left text-xs font-medium text-muted-foreground">
              <th class="px-3 py-2">Date</th>
              <th class="px-3 py-2">Source</th>
              <th class="px-3 py-2">KES</th>
              <th class="px-3 py-2">USD</th>
              <th class="px-3 py-2">Cytonn</th>
              <th class="px-3 py-2"></th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="h in history" :key="h.day" class="border-b last:border-0 hover:bg-muted/50 cursor-pointer" @click="selectedDay = h.day">
              <td class="px-3 py-2 font-medium">{{ fmtDay(h.day) }}</td>
              <td class="px-3 py-2 text-muted-foreground">{{ h.source || "-" }}</td>
              <td class="px-3 py-2">{{ h.shilling }}</td>
              <td class="px-3 py-2">{{ h.usd }}</td>
              <td class="px-3 py-2 font-semibold text-primary">{{ h.cytonn ?? "-" }}</td>
              <td class="px-3 py-2">
                <a :href="mmfPdfUrl(h.day) + '?download=true'" class="text-xs text-primary hover:underline" @click.stop>PDF</a>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>
  </div>
</template>
