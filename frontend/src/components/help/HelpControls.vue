<script setup lang="ts">
import { PhCompass, PhQuestion } from "@phosphor-icons/vue";
import { computed } from "vue";
import { useRoute } from "vue-router";
import { help, pageKey } from "@/lib/help";
import { shell } from "@/lib/shell";

const CONTROL =
  "inline-flex h-10 items-center gap-2 rounded-md px-2.5 sm:px-3 text-sm font-semibold text-band-foreground outline-none transition-colors duration-150 hover:bg-band-foreground/10 focus-visible:ring-2 focus-visible:ring-band-muted focus-visible:ring-inset";

const route = useRoute();
// A job aid belongs to a screen, not a route: the chat's chooser and one open section are different work, and the
// shell already knows which is on (useShellHere). A route with no aid shows no controls at all.
const key = computed(() => pageKey(route.path, shell.here.value?.view === "section"));

const tour = () => key.value && help.startTour(key.value);
const panel = () => key.value && help.openPanel(key.value);
</script>

<template>
  <template v-if="key">
    <button type="button" :class="CONTROL" title="Take a tour of this page" @click="tour">
      <PhCompass weight="bold" class="size-4" aria-hidden="true" />
      <span class="max-sm:sr-only">Take a Tour</span>
    </button>
    <button type="button" :class="[CONTROL, 'px-2 sm:px-2']" aria-label="Open the job aid for this page" title="Job aid" @click="panel">
      <PhQuestion weight="bold" class="size-4" aria-hidden="true" />
    </button>
  </template>
</template>
