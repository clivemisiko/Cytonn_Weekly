<script setup lang="ts">
import { PhCheckCircle, PhCircleNotch, PhDownloadSimple, PhMagnifyingGlass, PhMinusCircle, PhWarning, PhXCircle } from "@phosphor-icons/vue";
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useRoute } from "vue-router";
import { getNoticeHistory, getNoticeJob, getNoticeWatchStatus, noticeFileUrl, startNoticeJob, type NoticeHistoryRow, type NoticeJob, type NoticeKind, type NoticeWatchCheck } from "@/lib/api";

const props = defineProps<{ kind: NoticeKind; title: string; description: string }>();

const route = useRoute();
const fromLink = typeof route.query.day === "string" && /^\d{4}-\d{2}-\d{2}$/.test(route.query.day) ? route.query.day : "";
const day = ref(fromLink || new Date().toISOString().slice(0, 10));
const busy = ref(false);
const error = ref<string | null>(null);
const job = ref<NoticeJob | null>(null);
let timer: ReturnType<typeof setTimeout> | null = null;

const HIGHLIGHT = new Set(["Amount accepted", "New Borrowing/(Net Repayment)", "Real Return"]);
const kindLabel = (k: string) => (k === "switch" ? "Switch" : k === "tbill" ? "T-bill auction" : "Auction");
const rowClass = (label: string, first: boolean) => (first || HIGHLIGHT.has(label) ? "bg-[#0070C0] font-semibold text-white" : "");
const canCheck = computed(() => !!day.value && !busy.value);
const result = computed(() => job.value?.result ?? null);

async function poll(jobId: string) {
  try {
    job.value = await getNoticeJob(jobId);
  } catch (e) {
    busy.value = false;
    error.value = e instanceof Error ? e.message : "The check could not be followed.";
    return;
  }
  if (job.value.status === "running") {
    timer = setTimeout(() => poll(jobId), 1000);
    return;
  }
  busy.value = false;
  if (job.value.status === "failed") error.value = job.value.error;
}

async function check() {
  busy.value = true;
  error.value = null;
  job.value = null;
  try {
    const { job_id } = await startNoticeJob(props.kind, day.value);
    await poll(job_id);
  } catch (e) {
    busy.value = false;
    error.value = e instanceof Error ? e.message : "CBK's results could not be read.";
  }
}

const history = ref<NoticeHistoryRow[]>([]);
const historyError = ref(false);
const shortTime = (iso: string) => iso.replace("T", " ").slice(0, 16);

async function loadHistory() {
  try {
    history.value = (await getNoticeHistory(props.kind)).notices;
    historyError.value = false;
  } catch {
    historyError.value = true;
  }
}

const watchCheck = ref<NoticeWatchCheck | null>(null);

async function loadWatch() {
  try {
    watchCheck.value = (await getNoticeWatchStatus(props.kind)).check;
  } catch {
    watchCheck.value = null;
  }
}

onMounted(() => {
  loadHistory();
  loadWatch();
});
watch(() => job.value?.status, (status) => {
  if (status === "done") loadHistory();
});

onBeforeUnmount(() => {
  if (timer) clearTimeout(timer);
});

if (fromLink) check();
</script>

<template>
  <div class="mx-auto w-full max-w-4xl space-y-4 p-6">
    <div>
      <h1 class="text-lg font-semibold text-foreground">{{ title }}</h1>
      <p class="text-sm text-muted-foreground">{{ description }}</p>
    </div>
    <p v-if="watchCheck" class="rounded-lg border bg-card p-3 text-xs shadow-sm" :class="watchCheck.state === 'error' || watchCheck.state === 'email_failed' ? 'text-destructive' : 'text-muted-foreground'" aria-live="polite">
      Automatic watch, last looked at {{ shortTime(watchCheck.at) }} (EAT): {{ watchCheck.detail }}
    </p>
    <p v-else class="rounded-lg border bg-card p-3 text-xs text-muted-foreground shadow-sm">The automatic watch has not looked at CBK since the app last started.</p>
    <div class="flex flex-wrap items-end gap-3 rounded-lg border bg-card p-4 shadow-sm">
      <label class="space-y-1 text-xs font-medium text-foreground">
        Any day of the week
        <input v-model="day" type="date" class="block rounded-md border bg-background px-2 py-1.5 text-sm" />
      </label>
      <button type="button" class="inline-flex items-center gap-1.5 rounded-md bg-primary px-3 py-1.5 text-xs font-semibold text-primary-foreground shadow-sm hover:bg-primary/90 disabled:opacity-60" :disabled="!canCheck" @click="check">
        <PhMagnifyingGlass weight="bold" class="size-3.5" aria-hidden="true" /> {{ busy ? "Checking CBK..." : "Check CBK" }}
      </button>
    </div>
    <p v-if="busy && !(job && job.steps.length)" class="flex items-center gap-2 rounded-lg border bg-card p-4 text-sm text-foreground shadow-sm" aria-live="polite">
      <PhCircleNotch weight="bold" class="size-4 shrink-0 animate-spin text-primary motion-reduce:animate-none" aria-hidden="true" /> Starting the check...
    </p>
    <ol v-if="job && job.steps.length" class="space-y-1.5 rounded-lg border bg-card p-4 text-sm shadow-sm" aria-live="polite">
      <li v-for="(s, i) in job.steps" :key="i" class="flex items-start gap-2">
        <PhCircleNotch v-if="s.status === 'running'" weight="bold" class="mt-0.5 size-4 shrink-0 animate-spin text-primary motion-reduce:animate-none" aria-hidden="true" />
        <PhCheckCircle v-else-if="s.status === 'done'" weight="fill" class="mt-0.5 size-4 shrink-0 text-emerald-600" aria-hidden="true" />
        <PhXCircle v-else-if="s.status === 'failed'" weight="fill" class="mt-0.5 size-4 shrink-0 text-destructive" aria-hidden="true" />
        <PhMinusCircle v-else weight="bold" class="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
        <span class="text-foreground">
          {{ s.label }}
          <span v-if="s.detail" class="text-muted-foreground"> · {{ s.detail }}</span>
          <span v-if="s.status !== 'running' && s.seconds >= 1" class="text-muted-foreground"> · {{ s.seconds }}s</span>
        </span>
      </li>
    </ol>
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
          <a v-if="n.docx_url" :href="noticeFileUrl(n.docx_url)" class="inline-flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-xs font-medium text-foreground hover:bg-muted" download>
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
    <section class="space-y-2 rounded-lg border bg-card p-4 shadow-sm">
      <h2 class="text-sm font-semibold text-foreground">Previous notices</h2>
      <p v-if="historyError" class="text-sm text-muted-foreground">The list of previous notices could not be loaded. Reload the page to try again.</p>
      <p v-else-if="!history.length" class="text-sm text-muted-foreground">No notice has been saved yet. Each one made from now on is kept here.</p>
      <ul v-else class="divide-y text-sm">
        <li v-for="h in history" :key="h.value_date" class="flex flex-wrap items-center justify-between gap-2 py-2">
          <div>
            <span class="font-medium text-foreground">{{ h.value_date }}</span>
            <span class="text-muted-foreground">
              · {{ h.emailed_at ? `emailed ${shortTime(h.emailed_at)} to ${h.emailed_to.join(", ")}` : `made ${shortTime(h.saved_at)}, not emailed` }}
            </span>
          </div>
          <a :href="noticeFileUrl(h.docx_url)" class="inline-flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-xs font-medium text-foreground hover:bg-muted" download>
            <PhDownloadSimple weight="bold" class="size-3.5" aria-hidden="true" /> Download
          </a>
        </li>
      </ul>
    </section>
  </div>
</template>
