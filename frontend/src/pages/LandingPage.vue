<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import CytonnMark from "@/components/brand/CytonnMark.vue";
import Button from "@/components/ui/Button.vue";
import { authForgotPassword, authLogin } from "@/lib/api";
import { auth, setAuth } from "@/lib/auth";

const router = useRouter();

function greetingFor(hour: number): string {
  if (hour < 12) return "Good morning";
  if (hour < 18) return "Good afternoon";
  return "Good evening";
}
const greeting = ref<string | null>(null);
onMounted(() => (greeting.value = greetingFor(new Date().getHours())));
const hello = computed(() => greeting.value ?? "");

const email = ref("");
const password = ref("");
const showPassword = ref(false);
const error = ref("");
const loading = ref(false);
const showForgot = ref(false);
const forgotEmail = ref("");
const forgotSent = ref(false);
const forgotLoading = ref(false);

async function login() {
  error.value = "";
  if (!email.value.trim() || !password.value) {
    error.value = "Enter your email and password.";
    return;
  }
  loading.value = true;
  try {
    const result = await authLogin(email.value.trim(), password.value);
    setAuth(result.token, result.user);
    router.replace("/overview");
  } catch (err: unknown) {
    error.value = (err as Error).message || "Login failed.";
  } finally {
    loading.value = false;
  }
}

async function sendReset() {
  forgotLoading.value = true;
  try {
    await authForgotPassword(forgotEmail.value.trim());
    forgotSent.value = true;
  } catch {
    // Always show success to prevent email enumeration
    forgotSent.value = true;
  } finally {
    forgotLoading.value = false;
  }
}

// If already logged in, go to overview
onMounted(() => {
  if (auth.user) router.replace("/overview");
});

const rise = (order: number) => ({ animationDelay: `${order * 60}ms` });
</script>

<template>
  <main id="main" tabindex="-1" class="cw-skin min-h-[calc(100dvh-var(--topbar-h))] bg-cw-page px-4 pt-6 pb-6 sm:px-6">
    <div class="mx-auto flex w-full max-w-md flex-col items-center gap-6 text-center">
      <div class="rise-slow flex items-center gap-2 self-start text-left text-cw-brand" :style="rise(0)">
        <CytonnMark :size="44" />
        <div class="leading-none">
          <p class="text-2xl font-bold tracking-tight">Cytonn Weekly</p>
          <h1 class="mt-1 text-xs italic">Report generator</h1>
        </div>
      </div>

      <div class="rise-slow flex flex-col items-center gap-4 pt-6" :style="rise(1)">
        <CytonnMark :size="72" />
        <h2 class="text-2xl font-normal tracking-tight text-cw-accent">{{ hello }}</h2>
      </div>

      <!-- Login form -->
      <template v-if="!showForgot">
        <form class="rise-slow flex w-full flex-col gap-4" :style="rise(2)" @submit.prevent="login">
          <div class="flex flex-col gap-1.5 text-left">
            <label for="login-email" class="text-sm font-medium text-foreground">Email</label>
            <input
              id="login-email"
              v-model="email"
              type="email"
              autocomplete="username"
              required
              class="rounded-md border border-border bg-background px-3 py-2.5 text-sm text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-2 focus:ring-cw-accent"
              placeholder="you@cytonn.com"
            />
          </div>
          <div class="flex flex-col gap-1.5 text-left">
            <label for="login-password" class="text-sm font-medium text-foreground">Password</label>
            <div class="relative">
              <input
                id="login-password"
                v-model="password"
                :type="showPassword ? 'text' : 'password'"
                autocomplete="current-password"
                required
                class="w-full rounded-md border border-border bg-background px-3 py-2.5 pr-10 text-sm text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-2 focus:ring-cw-accent"
                placeholder="Your password"
              />
              <button
                type="button"
                tabindex="-1"
                class="absolute inset-y-0 right-0 flex items-center pr-3 text-muted-foreground hover:text-foreground"
                @click="showPassword = !showPassword"
              >
                <svg v-if="!showPassword" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="h-4 w-4"><path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"/><circle cx="12" cy="12" r="3"/></svg>
                <svg v-else xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="h-4 w-4"><path d="M17.94 17.94A10.07 10.07 0 0 1 12 20c-7 0-11-8-11-8a18.45 18.45 0 0 1 5.06-5.94M9.9 4.24A9.12 9.12 0 0 1 12 4c7 0 11 8 11 8a18.5 18.5 0 0 1-2.16 3.19m-6.72-1.07a3 3 0 1 1-4.24-4.24"/><line x1="1" y1="1" x2="23" y2="23"/></svg>
              </button>
            </div>
          </div>
          <p v-if="error" class="text-sm text-red-600 dark:text-red-400">{{ error }}</p>
          <Button type="submit" size="lg" class="h-12 w-full rounded-full" :disabled="loading">
            {{ loading ? "Signing in..." : "Sign in" }}
          </Button>
          <button type="button" class="text-sm text-muted-foreground hover:text-foreground" @click="showForgot = true; forgotEmail = email">
            Forgot password?
          </button>
        </form>
      </template>

      <!-- Forgot password form -->
      <template v-else>
        <div class="rise-slow flex w-full flex-col gap-4" :style="rise(2)">
          <template v-if="!forgotSent">
            <p class="text-sm text-muted-foreground">Enter your email and we will send you a link to reset your password.</p>
            <form class="flex flex-col gap-4" @submit.prevent="sendReset">
              <input
                v-model="forgotEmail"
                type="email"
                autocomplete="username"
                required
                class="rounded-md border border-border bg-background px-3 py-2.5 text-sm text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-2 focus:ring-cw-accent"
                placeholder="you@cytonn.com"
              />
              <Button type="submit" size="lg" class="h-12 w-full rounded-full" :disabled="forgotLoading">
                {{ forgotLoading ? "Sending..." : "Send reset link" }}
              </Button>
            </form>
          </template>
          <template v-else>
            <p class="text-sm text-foreground">If that email is registered, a reset link has been sent. Check your inbox.</p>
          </template>
          <button type="button" class="text-sm text-muted-foreground hover:text-foreground" @click="showForgot = false; forgotSent = false">
            Back to sign in
          </button>
        </div>
      </template>

      <p class="rise-slow mt-6 max-w-[47.5rem] rounded-3xl bg-cw-bubble px-5 py-3 text-xs text-foreground" :style="rise(4)">
        Access is by invitation only. If you do not have an account, ask your administrator.
      </p>
    </div>
  </main>
</template>
