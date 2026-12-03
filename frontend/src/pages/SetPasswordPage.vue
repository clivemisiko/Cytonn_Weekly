<script setup lang="ts">
import { onMounted, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import CytonnMark from "@/components/brand/CytonnMark.vue";
import Button from "@/components/ui/Button.vue";

import { authSetPassword } from "@/lib/api";

const route = useRoute();
const router = useRouter();

const token = ref("");
const password = ref("");
const confirm = ref("");
const error = ref("");
const loading = ref(false);
const done = ref(false);

onMounted(() => {
  token.value = (route.query.token as string) || "";
  if (!token.value) error.value = "No invitation token found. Use the link from your email.";
});

async function submit() {
  error.value = "";
  if (password.value.length < 8) {
    error.value = "Password must be at least 8 characters.";
    return;
  }
  if (password.value !== confirm.value) {
    error.value = "Passwords do not match.";
    return;
  }
  loading.value = true;
  try {
    await authSetPassword(token.value, password.value);
    done.value = true;
  } catch (err: unknown) {
    error.value = (err as Error).message || "Could not set password.";
  } finally {
    loading.value = false;
  }
}
</script>

<template>
  <main id="main" tabindex="-1" class="cw-skin min-h-[calc(100dvh-var(--topbar-h))] bg-cw-page px-4 pt-6 pb-6 sm:px-6">
    <div class="mx-auto flex w-full max-w-md flex-col items-center gap-6 text-center">
      <div class="flex items-center gap-2 self-start text-left text-cw-brand">
        <CytonnMark :size="44" />
        <div class="leading-none">
          <p class="text-2xl font-bold tracking-tight">Cytonn Weekly</p>
          <h1 class="mt-1 text-xs italic">Report generator</h1>
        </div>
      </div>

      <div class="flex flex-col items-center gap-4 pt-6">
        <CytonnMark :size="72" />
        <h2 class="text-2xl font-normal tracking-tight text-cw-accent">Set your password</h2>
      </div>

      <template v-if="!done">
        <form class="flex w-full flex-col gap-4" @submit.prevent="submit">
          <div class="flex flex-col gap-1.5 text-left">
            <label for="sp-password" class="text-sm font-medium text-foreground">New password</label>
            <input
              id="sp-password"
              v-model="password"
              type="password"
              autocomplete="new-password"
              required
              minlength="8"
              class="rounded-md border border-border bg-background px-3 py-2.5 text-sm text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-2 focus:ring-cw-accent"
              placeholder="At least 8 characters"
            />
          </div>
          <div class="flex flex-col gap-1.5 text-left">
            <label for="sp-confirm" class="text-sm font-medium text-foreground">Confirm password</label>
            <input
              id="sp-confirm"
              v-model="confirm"
              type="password"
              autocomplete="new-password"
              required
              class="rounded-md border border-border bg-background px-3 py-2.5 text-sm text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-2 focus:ring-cw-accent"
              placeholder="Same password again"
            />
          </div>
          <p v-if="error" class="text-sm text-red-600 dark:text-red-400">{{ error }}</p>
          <Button type="submit" size="lg" class="h-12 w-full rounded-full" :disabled="loading || !token">
            {{ loading ? "Setting password..." : "Set password" }}
          </Button>
        </form>
      </template>

      <template v-else>
        <p class="text-foreground">Your password is set. You can now sign in.</p>
        <Button size="lg" class="h-12 rounded-full px-7" @click="router.push('/')">Go to sign in</Button>
      </template>
    </div>
  </main>
</template>
