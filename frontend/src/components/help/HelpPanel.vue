<script setup lang="ts">
import { PhX } from "@phosphor-icons/vue";
import { DialogContent, DialogDescription, DialogOverlay, DialogPortal, DialogRoot, DialogTitle } from "reka-ui";
import { computed } from "vue";
import Button from "@/components/ui/Button.vue";
import { help } from "@/lib/help";
import { aidFor } from "@/lib/helptext";

const aid = computed(() => (help.panelKey.value ? aidFor(help.panelKey.value) : null));

// The store is reached from script, never from the template: in a typed inline handler vue-tsc reads `help` as a ref
// and asks for a `.value` the store has not got.
const close = () => help.closePanel();
const onOpen = (open: boolean) => {
  if (!open) help.closePanel();
};
const startTour = () => {
  if (aid.value) help.startTour(aid.value.key);
};
</script>

<template>
  <DialogRoot :open="!!aid" @update:open="onOpen">
    <DialogPortal>
      <DialogOverlay class="fixed inset-0 z-50 bg-black/30" />
      <DialogContent
        class="fixed inset-y-0 right-0 z-50 flex w-[min(28rem,100vw)] flex-col border-l bg-card shadow-lg outline-none"
        aria-describedby="help-purpose"
      >
        <div class="flex items-start justify-between gap-3 border-b px-5 py-4">
          <div class="min-w-0">
            <p class="eyebrow">Job aid</p>
            <DialogTitle id="help-title" class="text-lg font-semibold tracking-tight text-foreground">{{ aid?.label }}</DialogTitle>
          </div>
          <button
            type="button"
            class="-mt-1 -mr-1 grid size-8 shrink-0 place-items-center rounded-md text-muted-foreground outline-none hover:bg-muted hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring"
            aria-label="Close the job aid"
            @click="close"
          >
            <PhX weight="bold" class="size-4" aria-hidden="true" />
          </button>
        </div>

        <div v-if="aid" class="min-h-0 flex-1 space-y-6 overflow-y-auto px-5 py-5">
          <DialogDescription id="help-purpose" class="text-sm leading-relaxed text-foreground">{{ aid.purpose }}</DialogDescription>

          <section aria-labelledby="help-does" class="space-y-2.5">
            <h3 id="help-does" class="eyebrow">What you can do here</h3>
            <dl class="space-y-2.5">
              <div v-for="d in aid.does" :key="d.what" class="rounded-md border bg-muted px-3.5 py-2.5">
                <dt class="text-sm font-semibold text-foreground">{{ d.what }}</dt>
                <dd class="mt-0.5 text-sm leading-relaxed text-muted-foreground">{{ d.how }}</dd>
              </div>
            </dl>
          </section>

          <section aria-labelledby="help-watch" class="space-y-2.5">
            <h3 id="help-watch" class="eyebrow">Worth knowing</h3>
            <ul class="space-y-2">
              <li v-for="w in aid.watch" :key="w" class="flex gap-2.5 text-sm leading-relaxed text-foreground">
                <span class="mt-2 size-1.5 shrink-0 rounded-full bg-input" aria-hidden="true" />
                <span class="min-w-0">{{ w }}</span>
              </li>
            </ul>
          </section>
        </div>

        <div class="border-t px-5 py-4">
          <Button v-if="aid" class="w-full" @click="startTour">Take a tour of this page</Button>
        </div>
      </DialogContent>
    </DialogPortal>
  </DialogRoot>
</template>
