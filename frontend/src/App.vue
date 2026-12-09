<script setup lang="ts">
import { RouterView } from "vue-router";
import { auth } from "@/lib/auth";
import AttentionDialog from "@/components/AttentionDialog.vue";
import HelpPanel from "@/components/help/HelpPanel.vue";
import TourGuide from "@/components/help/TourGuide.vue";
import AppShell from "@/components/nav/AppShell.vue";
import TopBar from "@/components/nav/TopBar.vue";

/** Pages that stand alone (no shell, just the top bar). */
const STANDALONE = new Set(["/", "/set-password"]);
</script>

<template>
  <a
    href="#main"
    class="sr-only z-50 rounded-md bg-primary px-3 py-2 text-sm font-medium text-primary-foreground focus:not-sr-only focus:fixed focus:top-2 focus:left-2"
  >
    Skip to main content
  </a>
  <!-- Keyed on the path: another run is a fresh run view, while the overview's query can change under one page.
       The start page and set-password page stand alone; every other screen sits in the shell (the dev ribbon and the rail). -->
  <RouterView v-slot="{ Component, route }">
    <AppShell v-if="!STANDALONE.has(route.path) && auth.user?.role !== 'reviewer'">
      <component :is="Component" :key="route.path" />
    </AppShell>
    <template v-else>
      <TopBar />
      <component :is="Component" :key="route.path" />
    </template>
  </RouterView>
  <!-- The one dialog for an action that failed as a whole (lib/attention.ts); portalled to the body. -->
  <AttentionDialog />
  <!-- The job aids: the panel is portalled, the tour covers the whole window, so both sit outside the shell. -->
  <HelpPanel />
  <TourGuide />
</template>
