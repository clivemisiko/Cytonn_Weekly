<script setup lang="ts">
import { PhDownloadSimple, PhMagnifyingGlass, PhWarning } from "@phosphor-icons/vue";
import { computed, ref } from "vue";
import type { TbondNotices } from "@/lib/api";

const props = defineProps<{
  title: string;
  description: string;
  load: (day: string) => Promise<TbondNotices>;
  docxUrl: (friday: string, valueDate: string) => string;
}>();

const day = ref(new Date().toISOString().slice(0, 10));
const busy = ref(false);
const error = ref<string | null>(null);
const result = ref<TbondNotices | null>(null);

const HIGHLIGHT = new Set(["Amount accepted", "New Borrowing/(Net Repayment)", "Real Return"]);
const kindLabel = (k: string) => (k === "switch" ? "Switch" : k === "tbill" ? "T-bill auction" : "Auction");
const rowClass = (label: string, first: boolean) => (first || HIGHLIGHT.has(label) ? "bg-[#0070C0] font-semibold text-white" : "");
const canCheck = computed(() => !!day.value && !busy.value);

async function check() {
  busy.value = true;
  error.value = null;
  try {
    result.value = await props.load(day.value);
  } catch (e) {
    result.value = null;
    error.value = e instanceof Error ? e.message : "CBK's results could not be read.";
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <div class="mx-auto w-full max-w-4xl space-y-4 p-6">
    <div>
      <h1 class="text-lg font-semibold text-foreground">{{ title }}</h1>
      <p class="text-sm text-muted-foreground">{{ description }}</p>
    </div>
    <div class="flex flex-wrap items-end gap-3 rounded-lg border bg-card p-4 shadow-sm">
      <label class="space-y-1 text-xs font-medium text-foreground">
        Any day of the week
        <input v-model="day" type="date" class="block rounded-md border bg-background px-2 py-1.5 text-sm" />
      </label>
      <button type="button" class="inline-flex items-center gap-1.5 rounded-md bg-primary px-3 py-1.5 text-xs font-semibold text-primary-foreground shadow-sm hover:bg-primary/90 disabled:opacity-60" :disabled="!canCheck" @click="check">
        <PhMagnifyingGlass weight="bold" class="size-3.5" aria-hidden="true" /> {{ busy ? "Checking CBK..." : "Check CBK" }}
      </button>
    </div>
    <p v-if="error" class="rounded-md border border-destructive/40 bg-destructive/10 p-3 text-sm text-destructive" role="alert">{{ error }}</p>
    <template v-if="result">
      <p v-for="w in result.warnings" :key="w" class="flex gap-2 rounded-md border bg-card p-3 text-sm text-foreground">
        <PhWarning weight="bold" class="mt-0.5 size-4 shrink-0 text-amber-500" aria-hidden="true" /> {{ w }}
      </p>
      <section v-for="n in result.notices" :key="n.value_date" class="space-y-3 rounded-lg border bg-card p-4 shadow-sm">
        <div class="flex items-center justify-between gap-3">
          <h2 class="text-sm font-semibold text-foreground">
            {{ n.value_date }} · {{ kindLabel(n.kind) }}<template v-if="n.kind !== 'tbill'"> · {{ n.bonds.join(", ") }}</template>
          </h2>
          <a :href="docxUrl(result.week_ending, n.value_date)" class="inline-flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-xs font-medium text-foreground hover:bg-muted" download>
            <PhDownloadSimple weight="bold" class="size-3.5" aria-hidden="true" /> Download Word file
          </a>
        </div>
        <p v-for="w in n.warnings" :key="w" class="flex gap-2 text-sm text-foreground">
          <PhWarning weight="bold" class="mt-0.5 size-4 shrink-0 text-amber-500" aria-hidden="true" /> {{ w }}
        </p>
        <p v-for="p in n.paragraphs" :key="p" class="text-sm leading-relaxed text-foreground">{{ p }}</p>
        <table class="w-full border-collapse text-xs">
          <tbody>
            <tr v-for="(row, i) in n.grid" :key="i" :class="rowClass(row[0], i === 0)">
              <td v-for="(cell, c) in row" :key="c" class="border px-2 py-1" :class="c > 0 ? 'text-center' : ''">{{ cell }}</td>
            </tr>
          </tbody>
        </table>
        <p v-if="n.source_url" class="text-xs text-muted-foreground">Source: <a :href="n.source_url" class="underline" target="_blank" rel="noopener">CBK results PDF</a></p>
      </section>
    </template>
  </div>
</template>
