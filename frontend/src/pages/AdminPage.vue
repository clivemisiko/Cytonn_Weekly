<script setup lang="ts">
import { PhPlus, PhTrash, PhEnvelope, PhKey } from "@phosphor-icons/vue";
import { onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import Button from "@/components/ui/Button.vue";
import { addUser, getUsers, removeUser, resendInvite, resetPassword } from "@/lib/api";
import type { AdminUser } from "@/lib/api";
import { auth } from "@/lib/auth";
import { BACK_NONE, useBack } from "@/lib/nav";

useBack(BACK_NONE);
const router = useRouter();

const users = ref<AdminUser[]>([]);
const loading = ref(true);
const error = ref("");
const busy = ref<number | null>(null);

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
  try {
    const result = await getUsers();
    users.value = result.users;
  } catch (err: unknown) {
    error.value = (err as Error).message || "Could not load users.";
  } finally {
    loading.value = false;
  }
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
    </div>
  </main>
</template>
