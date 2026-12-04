<script setup lang="ts">
import { PhQuestion } from "@phosphor-icons/vue";
import { PopoverContent, PopoverPortal, PopoverRoot, PopoverTrigger } from "reka-ui";
import { computed } from "vue";
import { hintFor } from "@/lib/helptext";

const props = defineProps<{ name: string }>();
const hint = computed(() => hintFor(props.name));
</script>

<template>
  <PopoverRoot v-if="hint">
    <PopoverTrigger
      class="grid size-5 shrink-0 place-items-center rounded-full text-muted-foreground outline-none hover:bg-muted hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring"
      :aria-label="`Help: ${hint.label}`"
    >
      <PhQuestion weight="bold" class="size-3.5" aria-hidden="true" />
    </PopoverTrigger>
    <PopoverPortal>
      <PopoverContent
        side="top"
        :side-offset="6"
        :collision-padding="8"
        class="z-50 w-[min(18rem,calc(100vw-1rem))] rounded-md border bg-card p-3 text-sm leading-relaxed text-foreground shadow-lg outline-none"
      >
        {{ hint.body }}
      </PopoverContent>
    </PopoverPortal>
  </PopoverRoot>
</template>
