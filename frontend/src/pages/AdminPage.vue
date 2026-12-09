<script setup lang="ts">
import { PhPlus, PhTrash, PhEnvelope, PhKey } from "@phosphor-icons/vue";
import { onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import Button from "@/components/ui/Button.vue";
import {
  addUser,
  getAdminSchedule,
  getUsers,
  removeUser,
  resendInvite,
  resetPassword,
  runAutoDraftNow,
  saveSectionAssignments,
} from "@/lib/api";
import type { AdminScheduleResponse, AdminUser, AutoRunStatus, SectionAssignment } from "@/lib/api";
import { auth } from "@/lib/auth";
import { BACK_NONE, useBack } from "@/lib/nav";

useBack(BACK_NONE);
const router = useRouter();

const users = ref<AdminUser[]>([]);
const loading = ref(true);
const error = ref("");
const busy = ref<number | null>(null);

const schedule = ref<AdminScheduleResponse["schedule"] | null>(null);
const schedulePeriod = ref("");
const assignments = ref<SectionAssignment[]>([]);
const autoRuns = ref<AutoRunStatus[]>([]);
const assignmentDraft = ref<Record<string, string>>({});
const scheduleError = ref("");
const savingAssignments = ref(false);
const runningNow = ref(false);
const scheduleNotice = ref("");

// Add user form
const showAdd = ref(false);
const newEmail = ref("");
const newName = ref("");
const newRole = ref("analyst");
const addError = ref("");
const addLoading = ref(false);

onMounted(async () => {
  if (auth.user?.role !== "admin") {
    router.replace("/overview");
    return;
  }
  await refresh();
});

async function refresh() {
  loading.value = true;
  error.value = "";
  scheduleError.value = "";
  try {
    const [usersResult, scheduleResult] = await Promise.all([getUsers(), getAdminSchedule()]);
    users.value = usersResult.users;
    schedule.value = scheduleResult.schedule;
    schedulePeriod.value = scheduleResult.period;
    assignments.value = scheduleResult.assignments;
    autoRuns.value = scheduleResult.runs;
    const next: Record<string, string> = {};
    for (const item of scheduleResult.assignments) {
      next[item.slug] = item.current_analyst || "";
    }
    assignmentDraft.value = next;
  } catch (err: unknown) {
    error.value = (err as Error).message || "Could not load users.";
  } finally {
    loading.value = false;
  }
}

async function doSaveAssignments() {
  scheduleError.value = "";
  scheduleNotice.value = "";
  savingAssignments.value = true;
  try {
    const payload: Record<string, string | null> = {};
    for (const item of assignments.value) {
      const value = (assignmentDraft.value[item.slug] || "").trim();
      payload[item.slug] = value || null;
    }
    const res = await saveSectionAssignments(payload);
    assignments.value = res.assignments;
    scheduleNotice.value = "Section analyst assignments saved.";
  } catch (err: unknown) {
    scheduleError.value = (err as Error).message || "Could not save assignments.";
  } finally {
    savingAssignments.value = false;
  }
}

async function doRunNow() {
  scheduleError.value = "";
  scheduleNotice.value = "";
  runningNow.value = true;
  try {
    const res = await runAutoDraftNow();
    autoRuns.value = res.runs;
    scheduleNotice.value = `Auto-draft check ran for ${res.period}.`;
  } catch (err: unknown) {
    scheduleError.value = (err as Error).message || "Could not trigger auto-draft.";
  } finally {
    runningNow.value = false;
  }
}

function runStatusLabel(status: string): string {
  if (status === "finished") return "Ready for review";
  if (status === "not_started") return "Not started";
  return status.charAt(0).toUpperCase() + status.slice(1);
}

function runStatusClass(status: string): string {
  if (status === "finished") return "text-green-600 dark:text-green-400";
  if (status === "failed") return "text-red-600 dark:text-red-400";
  if (status === "running" || status === "queued") return "text-amber-600 dark:text-amber-400";
  return "text-muted-foreground";
}

async function doAdd() {
  addError.value = "";
  if (!newEmail.value.trim() || !newName.value.trim()) {
    addError.value = "Email and name are required.";
    return;
  }
  addLoading.value = true;
  try {
    await addUser(newEmail.value.trim(), newName.value.trim(), newRole.value);
    newEmail.value = "";
    newName.value = "";
    newRole.value = "analyst";
    showAdd.value = false;
    await refresh();
  } catch (err: unknown) {
    addError.value = (err as Error).message || "Could not add user.";
  } finally {
    addLoading.value = false;
  }
}

async function doRemove(u: AdminUser) {
  if (!confirm(`Remove ${u.name} (${u.email})? They will lose access.`)) return;
  busy.value = u.user_id;
  try {
    await removeUser(u.user_id);
    await refresh();
  } catch (err: unknown) {
    error.value = (err as Error).message || "Could not remove user.";
  } finally {
    busy.value = null;
  }
}

async function doResend(u: AdminUser) {
  busy.value = u.user_id;
  try {
    await resendInvite(u.user_id);
    await refresh();
  } catch (err: unknown) {
    error.value = (err as Error).message || "Could not resend invite.";
  } finally {
    busy.value = null;
  }
}

async function doReset(u: AdminUser) {
  if (!confirm(`Reset password for ${u.name}? They will get a new invite email.`)) return;
  busy.value = u.user_id;
  try {
    await resetPassword(u.user_id);
    await refresh();
  } catch (err: unknown) {
    error.value = (err as Error).message || "Could not reset password.";
  } finally {
    busy.value = null;
  }
}

function statusOf(u: AdminUser): string {
  if (u.password_set_at) return "Active";
  if (u.invite_sent_at) return "Invited";
  return "Pending";
}

function statusClass(u: AdminUser): string {
  if (u.password_set_at) return "text-green-600 dark:text-green-400";
  if (u.invite_sent_at) return "text-amber-600 dark:text-amber-400";
  return "text-muted-foreground";
}
</script>

<template>
  <main id="main" tabindex="-1" class="cw-skin min-h-[calc(100dvh-var(--topbar-h))] bg-cw-page px-4 pt-6 pb-6 sm:px-6">
    <div class="mx-auto w-full max-w-3xl">
      <h1 class="text-2xl font-bold text-foreground">User management</h1>
      <p class="mt-1 text-sm text-muted-foreground">Add or remove team members, resend invites, and reset passwords.</p>

      <p v-if="error" class="mt-4 text-sm text-red-600 dark:text-red-400">{{ error }}</p>

      <div class="mt-6 flex items-center justify-between">
        <span class="text-sm text-muted-foreground">{{ users.length }} / 12 seats</span>
        <Button v-if="!showAdd" size="sm" class="gap-1.5" @click="showAdd = true">
          <PhPlus class="size-4" weight="bold" />
          Add user
        </Button>
      </div>

      <!-- Add user form -->
      <form v-if="showAdd" class="mt-4 rounded-lg border border-border bg-background p-4" @submit.prevent="doAdd">
        <div class="grid gap-3 sm:grid-cols-3">
          <div class="flex flex-col gap-1">
            <label class="text-xs font-medium text-muted-foreground">Email</label>
            <input
              v-model="newEmail"
              type="email"
              required
              class="rounded-md border border-border bg-background px-2.5 py-2 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-cw-accent"
              placeholder="user@cytonn.com"
            />
          </div>
          <div class="flex flex-col gap-1">
            <label class="text-xs font-medium text-muted-foreground">Name</label>
            <input
              v-model="newName"
              type="text"
              required
              class="rounded-md border border-border bg-background px-2.5 py-2 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-cw-accent"
              placeholder="Full name"
            />
          </div>
          <div class="flex flex-col gap-1">
            <label class="text-xs font-medium text-muted-foreground">Role</label>
            <select
              v-model="newRole"
              class="rounded-md border border-border bg-background px-2.5 py-2 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-cw-accent"
            >
              <option value="analyst">Analyst</option>
              <option value="admin">Admin</option>
            </select>
          </div>
        </div>
        <p v-if="addError" class="mt-2 text-sm text-red-600 dark:text-red-400">{{ addError }}</p>
        <div class="mt-3 flex gap-2">
          <Button type="submit" size="sm" :disabled="addLoading">{{ addLoading ? "Adding..." : "Add and send invite" }}</Button>
          <Button type="button" size="sm" variant="outline" @click="showAdd = false">Cancel</Button>
        </div>
      </form>

      <!-- User list -->
      <div v-if="loading" class="mt-6 text-sm text-muted-foreground">Loading...</div>
      <ul v-else class="mt-4 divide-y divide-border rounded-lg border border-border bg-background">
        <li v-for="u in users" :key="u.user_id" class="flex flex-wrap items-center gap-x-4 gap-y-2 px-4 py-3">
          <div class="min-w-0 flex-1">
            <p class="truncate text-sm font-medium text-foreground">
              {{ u.name }}
              <span v-if="u.role === 'admin'" class="ml-1 rounded bg-cw-chip px-1.5 py-0.5 text-xs text-muted-foreground">admin</span>
            </p>
            <p class="truncate text-xs text-muted-foreground">{{ u.email }}</p>
          </div>
          <span class="text-xs font-medium" :class="statusClass(u)">{{ statusOf(u) }}</span>
          <div class="flex gap-1">
            <button
              v-if="!u.password_set_at"
              :title="u.invite_sent_at ? 'Resend invite' : 'Send invite'"
              class="rounded p-1.5 text-muted-foreground hover:bg-muted hover:text-foreground disabled:opacity-40"
              :disabled="busy === u.user_id"
              @click="doResend(u)"
            >
              <PhEnvelope class="size-4" />
            </button>
            <button
              v-if="u.password_set_at"
              title="Reset password"
              class="rounded p-1.5 text-muted-foreground hover:bg-muted hover:text-foreground disabled:opacity-40"
              :disabled="busy === u.user_id"
              @click="doReset(u)"
            >
              <PhKey class="size-4" />
            </button>
            <button
              v-if="u.user_id !== auth.user?.user_id"
              title="Remove user"
              class="rounded p-1.5 text-muted-foreground hover:bg-red-100 hover:text-red-600 dark:hover:bg-red-900/30 dark:hover:text-red-400 disabled:opacity-40"
              :disabled="busy === u.user_id"
              @click="doRemove(u)"
            >
              <PhTrash class="size-4" />
            </button>
          </div>
        </li>
      </ul>

      <!-- Weekly auto-draft schedule & section owners -->
      <section class="mt-10 border-t border-border pt-8">
        <div class="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 class="text-xl font-bold text-foreground">Weekly auto-draft &amp; analyst notifications</h2>
            <p class="mt-1 text-sm text-muted-foreground">
              Assign the analyst to notify as each section finishes drafting for {{ schedulePeriod || "this week" }}.
            </p>
          </div>
          <Button size="sm" :disabled="runningNow || loading" @click="doRunNow">
            {{ runningNow ? "Starting..." : "Run weekly auto-draft now" }}
          </Button>
        </div>

        <p v-if="scheduleError" class="mt-3 text-sm text-red-600 dark:text-red-400">{{ scheduleError }}</p>
        <p v-if="scheduleNotice" class="mt-3 text-sm text-green-600 dark:text-green-400">{{ scheduleNotice }}</p>

        <div v-if="schedule" class="mt-4 rounded-lg border border-border bg-background p-4 text-sm">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <span class="font-medium text-foreground">
              Scheduler:
              <span :class="schedule.enabled ? 'text-green-600 dark:text-green-400' : 'text-amber-600 dark:text-amber-400'">
                {{ schedule.enabled ? "Enabled" : "Disabled (CYTONN_AUTO_DRAFT_ENABLED != 1)" }}
              </span>
              · Email intake:
              <span :class="schedule.ingest_enabled ? 'text-green-600 dark:text-green-400' : 'text-muted-foreground'">
                {{ schedule.ingest_enabled ? "Configured" : "Off" }}
              </span>
            </span>
            <span class="text-xs text-muted-foreground">
              Window ({{ schedule.timezone }}): Fri {{ schedule.start_fri }} → Sat {{ schedule.cutoff_sat }} cutoff (DP ≥ {{ schedule.dp_ready_sat }}), polls every {{ schedule.poll_minutes }} min
            </span>
          </div>
        </div>

        <form v-if="assignments.length" class="mt-4 rounded-lg border border-border bg-background p-4" @submit.prevent="doSaveAssignments">
          <h3 class="text-sm font-semibold text-foreground">Section analyst assignments</h3>
          <div class="mt-3 grid gap-3 sm:grid-cols-2">
            <div v-for="item in assignments" :key="item.slug" class="flex flex-col gap-1">
              <label class="text-xs font-medium text-muted-foreground">{{ item.title }}</label>
              <select
                v-model="assignmentDraft[item.slug]"
                class="rounded-md border border-border bg-background px-2.5 py-2 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-cw-accent"
              >
                <option value="">All analysts (fallback)</option>
                <option v-for="u in users" :key="u.email" :value="u.email">
                  {{ u.name }} ({{ u.email }})
                </option>
              </select>
            </div>
          </div>
          <div class="mt-4">
            <Button type="submit" size="sm" :disabled="savingAssignments">
              {{ savingAssignments ? "Saving..." : "Save assignments" }}
            </Button>
          </div>
        </form>

        <ul v-if="autoRuns.length" class="mt-4 divide-y divide-border rounded-lg border border-border bg-background">
          <li v-for="r in autoRuns" :key="r.section" class="flex flex-wrap items-center justify-between gap-2 px-4 py-3 text-sm">
            <div class="min-w-0">
              <p class="font-medium text-foreground">{{ r.section_title }}</p>
              <p v-if="r.last_error" class="text-xs text-muted-foreground">{{ r.last_error }}</p>
              <p v-else-if="r.notified_at" class="text-xs text-muted-foreground">Analyst notified at {{ r.notified_at }}</p>
            </div>
            <div class="flex items-center gap-3">
              <span class="text-xs font-medium" :class="runStatusClass(r.status)">
                {{ runStatusLabel(r.status) }}
              </span>
              <router-link
                v-if="r.review_id"
                :to="`/reviews/${r.review_id}`"
                class="text-xs font-medium text-cw-accent hover:underline"
              >
                Open review
              </router-link>
            </div>
          </li>
        </ul>
      </section>
    </div>
  </main>
</template>
