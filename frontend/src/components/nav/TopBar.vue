<script setup lang="ts">
import { PhArrowLeft, PhHouse, PhList } from "@phosphor-icons/vue";
import { computed } from "vue";
import { RouterLink, useRoute, useRouter } from "vue-router";
import { HOME, mayLeave, useBackTarget } from "@/lib/nav";
import { shell } from "@/lib/shell";
import { authLogout } from "@/lib/api";
import { auth, clearAuth } from "@/lib/auth";
import HelpControls from "@/components/help/HelpControls.vue";
import ThemeToggle from "./ThemeToggle.vue";

// One look for Home and Back: 40px tall (the touch target), text and icon in the band's ink, a visible focus ring.
const CONTROL =
  "inline-flex h-10 items-center gap-2 rounded-md px-2.5 sm:px-3 text-sm font-semibold text-band-foreground outline-none transition-colors duration-150 hover:bg-band-foreground/10 focus-visible:ring-2 focus-visible:ring-band-muted focus-visible:ring-inset disabled:cursor-not-allowed disabled:text-band-muted/60 disabled:hover:bg-transparent aria-[current=page]:text-band-muted";

const router = useRouter();
const route = useRoute();
const back = useBackTarget();
const atHome = computed(() => route.path === HOME);
const backTo = computed(() => (back.value.kind === "go" || back.value.kind === "href" ? back.value.to : "Chat"));

function goBack() {
  if (!mayLeave()) return;
  const target = back.value;
  if (target.kind === "go") target.go();
  else void router.push(target.kind === "href" ? target.href : HOME);
}
const isAdmin = computed(() => auth.user?.role === "admin");
const canAssign = computed(() => auth.user?.role === "admin" || auth.user?.role === "reviewer");
const isLoggedIn = computed(() => !!auth.user);

function logout() {
  void authLogout().catch(() => undefined); // clears the session cookie; the token goes either way
  clearAuth();
  void router.push("/");
}
</script>

<template>
  <header class="sticky top-0 z-40 flex h-(--topbar-h) border-b border-band-rule bg-band text-band-foreground shadow-[0_1px_2px_0_rgba(0,0,0,0.03)] dark:shadow-[0_1px_2px_0_rgba(0,0,0,0.4)]">
    <!-- The wordmark sits over the rail and is as wide as it is (56px from 768px, 224px from 1366px), so the top bar reads
         as the rail's header. It is text and a dot: the project has no logo. Both widths are written as min-[...px]:
         because Tailwind sorts those before the named `md:`, which would then beat the 1366px one. -->
    <p
      class="flex h-full shrink-0 items-center gap-2 px-3 text-sm font-semibold tracking-tight whitespace-nowrap"
      :class="route.path !== '/' && 'min-[768px]:hidden'"
    >
      <span class="brand-dot size-2.5 shrink-0 rounded-full bg-primary" aria-hidden="true" />
      <span class="leading-none">Cytonn <span class="mt-0.5 block text-[0.625rem] font-medium tracking-[0.3em] text-band-muted uppercase">Weekly</span></span>
    </p>
    <nav aria-label="App" class="flex h-full min-w-0 flex-1 items-center gap-1 px-2 sm:px-4">
      <button v-if="route.path !== '/'" type="button" :class="[CONTROL, 'min-[768px]:hidden']" :aria-expanded="shell.menu.value" aria-label="Menu" @click="shell.menu.value = !shell.menu.value">
        <PhList weight="bold" class="size-4" aria-hidden="true" />
        <span class="max-sm:sr-only">Menu</span>
      </button>
      <RouterLink v-slot="{ href, navigate }" :to="HOME" custom>
        <a
          :href="href"
          aria-label="Home"
          :aria-current="atHome ? 'page' : undefined"
          :class="CONTROL"
          @click="(event) => (mayLeave() ? navigate(event) : event.preventDefault())"
        >
          <PhHouse weight="bold" class="size-4" aria-hidden="true" />
          <span class="max-sm:sr-only">Home</span>
        </a>
      </RouterLink>
      <button
        type="button"
        :class="CONTROL"
        :disabled="back.kind === 'none'"
        :aria-label="back.kind === 'none' ? 'Back (this is the start screen)' : `Back to ${backTo}`"
        :title="back.kind === 'none' ? 'This is the start screen' : `Back to ${backTo}`"
        @click="goBack"
      >
        <PhArrowLeft weight="bold" class="size-4" aria-hidden="true" />
        <span class="max-sm:sr-only">Back</span>
      </button>
      <div v-if="back.kind !== 'none' && backTo !== 'Chat'" class="hidden items-center gap-1.5 px-2 text-xs font-medium text-band-muted md:flex">
        <span class="opacity-40">/</span>
        <span class="font-semibold text-band-foreground/90 capitalize">{{ backTo === "all sections" ? "Section workspace" : backTo }}</span>
      </div>
      <div class="ml-auto flex items-center gap-1">
        <HelpControls />
        <ThemeToggle />
        <template v-if="isLoggedIn">
          <RouterLink v-if="canAssign" to="/assignments" :class="CONTROL" title="Assign sections to analysts">
            <span class="max-sm:sr-only">Assignments</span>
          </RouterLink>
          <RouterLink v-if="isAdmin" to="/admin" :class="CONTROL" title="Manage users">
            <span class="max-sm:sr-only">Users</span>
          </RouterLink>
          <button type="button" :class="CONTROL" title="Sign out" @click="logout">
            <span class="max-sm:sr-only">Sign out</span>
          </button>
        </template>
      </div>
    </nav>
  </header>
</template>
