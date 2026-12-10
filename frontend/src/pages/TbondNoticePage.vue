<script setup lang="ts">
import { PhDownloadSimple, PhMagnifyingGlass, PhWarning } from "@phosphor-icons/vue";
import { computed, ref } from "vue";
import { getTbillNotices, getTbondNotices, tbillDocxUrl, tbondDocxUrl } from "@/lib/api";
import type { TbondNotices } from "@/lib/api";

const latestFriday = () => {
  const d = new Date();
  d.setDate(d.getDate() - ((d.getDay() + 2) % 7));
  return d.toISOString().slice(0, 10);
};
const friday = ref(latestFriday());
const busy = ref(false);
const error = ref<string | null>(null);
const result = ref<TbondNotices | null>(null);
const bills = ref<TbondNotices | null>(null);
const billError = ref<string | null>(null);

const groups = computed(() =>
  result.value || bills.value || error.value || billError.value
    ? [
        { title: "T-Bond auction results", data: result.value, error: error.value, url: tbondDocxUrl },
        { title: "T-bill performance", data: bills.value, error: billError.value, url: tbillDocxUrl },
      ]
    : [],
);
const HIGHLIGHT = new Set(["Amount accepted", "New Borrowing/(Net Repayment)", "Real Return"]);
const isFriday = computed(() => new Date(`${friday.value}T00:00:00`).getDay() === 5);

async function check() {
  busy.value = true;
  error.value = null;
  billError.value = null;
  const reason = (e: unknown) => (e instanceof Error ? e.message : "CBK's results could not be read.");
  const [bonds, billsResult] = await Promise.allSettled([getTbondNotices(friday.value), getTbillNotices(friday.value)]);
  result.value = bonds.status === "fulfilled" ? bonds.value : null;
  error.value = bonds.status === "rejected" ? reason(bonds.reason) : null;
  bills.value = billsResult.status === "fulfilled" ? billsResult.value : null;
  billError.value = billsResult.status === "rejected" ? reason(billsResult.reason) : null;
  busy.value = false;
}
const rowClass = (label: string, first: boolean) =>
  first ? "bg-[#0070C0] font-semibold text-white" : HIGHLIGHT.has(label) ? "bg-[#0070C0] font-semibold text-white" : "";
</script>

<template>
  <div class="mx-auto w-full max-w-4xl space-y-4 p-6">
    <div>
      <h1 class="text-lg font-semibold text-foreground">Auction results</h1>
      <p class="text-sm text-muted-foreground">
        Checks CBK for the T-bond auctions (primary auctions and switches) and the T-bill auction held in the week, and drafts a Word file for each. Pick the Friday that week ends on, which also gives the T-bill auction that settles the following Monday.
      </p>
    </div>
    <div class="flex flex-wrap items-end gap-3 rounded-lg border bg-card p-4 shadow-sm">
      <label class="space-y-1 text-xs font-medium text-foreground">
        Week ending (a Friday)
        <input v-model="friday" type="date" class="block rounded-md border bg-background px-2 py-1.5 text-sm" />
      </label>
      <button type="button" class="inline-flex items-center gap-1.5 rounded-md bg-primary px-3 py-1.5 text-xs font-semibold text-primary-foreground shadow-sm hover:bg-primary/90 disabled:opacity-60" :disabled="busy || !isFriday" @click="check">
        <PhMagnifyingGlass weight="bold" class="size-3.5" aria-hidden="true" /> {{ busy ? "Checking CBK..." : "Check CBK" }}
      </button>
      <p v-if="!isFriday" class="text-xs text-destructive">Pick the Friday the week ends on.</p>
    </div>
    <template v-for="group in groups" :key="group.title">
      <h2 class="pt-2 text-base font-semibold text-foreground">{{ group.title }}</h2>
      <p v-if="group.error" class="rounded-md border border-destructive/40 bg-destructive/10 p-3 text-sm text-destructive" role="alert">{{ group.error }}</p>
      <template v-if="group.data">
        <p v-for="w in group.data.warnings" :key="w" class="flex gap-2 rounded-md border bg-card p-3 text-sm text-foreground">
          <PhWarning weight="bold" class="mt-0.5 size-4 shrink-0 text-amber-500" aria-hidden="true" /> {{ w }}
        </p>
        <section v-for="n in group.data.notices" :key="n.value_date" class="space-y-3 rounded-lg border bg-card p-4 shadow-sm">
          <div class="flex items-center justify-between gap-3">
            <h3 class="text-sm font-semibold text-foreground">
              {{ n.value_date }} · {{ n.kind === "switch" ? "Switch" : n.kind === "tbill" ? "T-bill auction" : "Auction" }}
              <template v-if="n.kind !== 'tbill'">· {{ n.bonds.join(", ") }}</template>
            </h3>
            <a :href="group.url(group.data.week_ending, n.value_date)" class="inline-flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-xs font-medium text-foreground hover:bg-muted" download>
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
    </template>
  </div>
</template>
