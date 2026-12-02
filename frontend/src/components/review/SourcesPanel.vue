<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from "vue";
import * as api from "@/lib/api";
import { NEEDS_TITLES } from "@/lib/sources";
import { sectionTitles } from "@/lib/topic";
import type { GatherLook, ReportChoice, SectionSummary, SourceMeta, SourcePiece, SourcesListing } from "@/lib/types";
import Notice from "./Notice.vue";
import SourcePieceCard from "./SourcePieceCard.vue";

/**
 * The pages each piece of this section is written from (Amazon Bedrock drafts only; the screen shows it for no other
 * provider). The tool searches for them when a draft starts and the analyst can add more; a piece with no source comes
 * back unavailable, and every quote it uses is checked against the saved text. The panel holds what an analyst must
 * act on, so it never folds.
 */
const props = defineProps<{
  section: SectionSummary;
  report: ReportChoice;
  /** A Focus's typed section titles, one per line: they name its pieces. */
  titles: string;
  disabled: boolean;
}>();
const emit = defineEmits<{ pieces: [pieces: SourcePiece[] | null] }>();

const LOOK_UP_AFTER_MS = 400; // a Focus's titles are looked up once typing pauses
const listing = ref<SourcesListing | null>(null);
const error = ref<string | null>(null);
const loading = ref(false);
const needsTitles = computed(() => props.section.needs_topic && sectionTitles(props.titles).length === 0);

let latest = 0;
let timer: ReturnType<typeof setTimeout> | undefined;
async function load() {
  const mine = ++latest;
  if (needsTitles.value) {
    listing.value = null;
    error.value = null;
    loading.value = false;
    return;
  }
  loading.value = true;
  try {
    const next = await api.getSources(props.section.slug, props.report, props.titles);
    if (mine !== latest) return; // a newer lookup is under way
    listing.value = next;
    error.value = null;
  } catch (err) {
    if (mine !== latest) return;
    listing.value = null;
    error.value = (err as api.ApiError).message;
  } finally {
    if (mine === latest) loading.value = false;
  }
}
// Another section or report must never show the last one's pieces while its own are read.
watch(
  () => [props.section.slug, props.report.type, props.report.period] as const,
  () => {
    latest++;
    listing.value = null;
    error.value = null;
  },
);
watch(
  () => [props.section.slug, props.report.type, props.report.period, props.titles] as const,
  () => {
    clearTimeout(timer);
    timer = setTimeout(load, props.section.needs_topic ? LOOK_UP_AFTER_MS : 0);
  },
  { immediate: true },
);
onBeforeUnmount(() => {
  clearTimeout(timer);
  latest++;
});

const pieces = computed(() => listing.value?.pieces ?? []);
// What the screen knows of which pieces lack sources: null while it does not know, so it never names one by guess.
watch([listing, needsTitles], () => emit("pieces", listing.value ? listing.value.pieces : needsTitles.value ? [] : null), { deep: true, immediate: true });
function update(subject: string, sources: SourceMeta[], gather?: GatherLook | null) {
  if (!listing.value) return;
  const piece = listing.value.pieces.find((p) => p.subject === subject);
  if (!piece) return;
  piece.sources = sources;
  if (gather !== undefined) piece.gather = gather;
}
const sites = computed(() => listing.value?.approved_sites ?? []);
/** A section whose pieces are fixed (Digital Payments' companies) needs no typing: the draft searches every piece itself, so the
 *  cards are an optional extra, folded away. A Focus names its pieces by the titles typed above, so it keeps the open list. */
const auto = computed(() => !props.section.needs_topic);
const saved = computed(() => pieces.value.reduce((n, p) => n + p.sources.length, 0));
</script>

<template>
  <section v-if="!listing || listing.uses_sources" aria-labelledby="sources-title" class="space-y-4 rounded-lg border border-t-[3px] border-t-primary bg-card p-6">
    <div class="space-y-1">
      <h2 id="sources-title" class="text-lg font-semibold">Sources</h2>
      <p class="text-sm text-muted-foreground">
        Drafts are generated exclusively from the verified source documents listed below. Sources are gathered automatically when drafting starts, or you can add them in advance by URL or direct text. All citations are cross-referenced word-for-word against these saved records during analyst review.
      </p>
    </div>

    <p v-if="auto" class="text-sm font-medium">The tool searches the web for every company itself when you click Create draft. There is nothing to do here.</p>
    <p v-if="needsTitles" role="status" class="text-sm">{{ NEEDS_TITLES }}</p>
    <p v-else-if="loading && !listing" role="status" class="text-sm text-muted-foreground">Reading the saved sources…</p>
    <Notice v-if="error" role="alert" class="font-medium">{{ error }}</Notice>

    <component :is="auto ? 'details' : 'div'" v-if="pieces.length" class="rounded-md" :class="auto ? 'border' : ''">
      <summary v-if="auto" class="cursor-pointer rounded-md px-3 py-2 text-sm font-medium outline-none focus-visible:ring-2 focus-visible:ring-ring">
        Add your own sources (optional){{ saved ? `, ${saved} saved` : "" }}
      </summary>
      <ul class="space-y-3" :class="auto ? 'border-t p-3' : ''" aria-label="Pieces of this section">
        <SourcePieceCard
          v-for="(p, i) in pieces"
          :key="`${section.slug}:${p.subject}`"
          :piece="p"
          :uid="`${section.slug}-${i}`"
          :slug="section.slug"
          :report="report"
          :titles="titles"
          :disabled="disabled"
          :auto="auto"
          @update="(s, g) => update(p.subject, s, g)"
        />
      </ul>
    </component>

    <details v-if="sites.length" class="text-sm">
      <summary class="cursor-pointer rounded-sm font-medium outline-none focus-visible:ring-2 focus-visible:ring-ring">Known sites ({{ sites.length }})</summary>
      <ul class="mt-2 grid gap-x-6 gap-y-1 font-mono text-xs sm:grid-cols-2">
        <li v-for="s in sites" :key="s" class="[overflow-wrap:anywhere]">{{ s }}</li>
      </ul>
    </details>
  </section>
</template>
