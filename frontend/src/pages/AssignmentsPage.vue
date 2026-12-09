<script setup lang="ts">
import { onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import Button from "@/components/ui/Button.vue";
import { getAssignments, saveSectionAssignments } from "@/lib/api";
import type { AssignmentsResponse } from "@/lib/api";
import { auth } from "@/lib/auth";
import { BACK_NONE, useBack } from "@/lib/nav";

useBack(BACK_NONE);
const router = useRouter();

const data = ref<AssignmentsResponse | null>(null);
const draft = ref<Record<string, string>>({});
const loading = ref(true);
const saving = ref(false);
const error = ref("");
const notice = ref("");

onMounted(async () => {
  if (auth.user?.role !== "admin" && auth.user?.role !== "reviewer") {
    router.replace("/overview");
    return;
  }
  try {
    const res = await getAssignments();
    data.value = res;
    draft.value = Object.fromEntries(res.assignments.map((a) => [a.slug, a.current_analyst || ""]));
  } catch (err: unknown) {
    error.value = (err as Error).message || "Could not load assignments.";
  } finally {
    loading.value = false;
  }
});

async function save() {
  if (!data.value) return;
  error.value = "";
  notice.value = "";
  saving.value = true;
  try {
    const payload: Record<string, string | null> = {};
    for (const item of data.value.assignments) payload[item.slug] = (draft.value[item.slug] || "").trim() || null;
    const res = await saveSectionAssignments(payload);
    data.value = { ...data.value, assignments: res.assignments };
    notice.value = res.emailed.length
      ? `Saved. ${res.emailed.length} analyst${res.emailed.length === 1 ? " was" : "s were"} emailed.`
      : "Saved. Nobody new was assigned, so no email was sent.";
  } catch (err: unknown) {
    error.value = (err as Error).message || "Could not save assignments.";
  } finally {
    saving.value = false;
  }
}
</script>

<template>
  <main class="mx-auto max-w-3xl px-4 py-8">
    <h1 class="text-2xl font-bold text-foreground">Assign sections</h1>
    <p class="mt-1 text-sm text-muted-foreground">
      Choose who drafts each section for {{ data?.period || "this week" }}. Saving emails each newly assigned analyst the files that section needs.
    </p>
    <p v-if="loading" class="mt-6 text-sm text-muted-foreground">Loading...</p>
    <p v-if="error" class="mt-4 text-sm text-red-600 dark:text-red-400">{{ error }}</p>
    <p v-if="notice" class="mt-4 text-sm text-green-600 dark:text-green-400">{{ notice }}</p>

    <form v-if="data" class="mt-6 space-y-4" @submit.prevent="save">
      <div v-for="item in data.assignments" :key="item.slug" class="rounded-lg border border-border bg-background p-4">
        <label class="text-sm font-semibold text-foreground" :for="`assign-${item.slug}`">{{ item.title }}</label>
        <select
          :id="`assign-${item.slug}`"
          v-model="draft[item.slug]"
          class="mt-2 w-full rounded-md border border-border bg-background px-2.5 py-2 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-cw-accent"
        >
          <option value="">Nobody yet</option>
          <option v-if="item.current_analyst && !data.analysts.some((u) => u.email === item.current_analyst)" :value="item.current_analyst">
            {{ item.current_analyst }}
          </option>
          <option v-for="u in data.analysts" :key="u.email" :value="u.email">{{ u.name }} ({{ u.email }})</option>
        </select>
        <p v-if="data.required[item.slug]?.length" class="mt-2 text-xs text-muted-foreground">
          Needs: {{ data.required[item.slug].join("; ") }}
        </p>
        <p v-else-if="data.writes_own.includes(item.slug)" class="mt-2 text-xs text-muted-foreground">
          The analyst writes this section; the tool only gathers research notes.
        </p>
        <p v-else class="mt-2 text-xs text-muted-foreground">No files needed: the tool fetches its sources and drafts it.</p>
      </div>
      <Button type="submit" :disabled="saving">{{ saving ? "Saving..." : "Save assignments" }}</Button>
    </form>
  </main>
</template>
