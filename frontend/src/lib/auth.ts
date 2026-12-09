/**
 * Auth state: JWT token storage, current user, login/logout.
 *
 * The token lives in localStorage so it survives page reloads; it is read once at
 * startup and kept in memory after that.  Every `request()` call in api.ts reads
 * `getToken()` to set the Authorization header.
 */

import { reactive, readonly } from "vue";

export interface AuthUser {
  user_id: number;
  email: string;
  name: string;
  role: "admin" | "analyst" | "reviewer";
}

interface AuthState {
  /** null while we have not checked yet, false when checked and not logged in, true when logged in. */
  ready: boolean;
  user: AuthUser | null;
  token: string | null;
}

const TOKEN_KEY = "cytonn_token";

const state = reactive<AuthState>({
  ready: false,
  user: null,
  token: null,
});

/** Read-only reactive state the UI can watch. */
export const auth = readonly(state);

export function getToken(): string | null {
  return state.token;
}

export function setAuth(token: string, user: AuthUser): void {
  state.token = token;
  state.user = user;
  state.ready = true;
  try {
    localStorage.setItem(TOKEN_KEY, token);
  } catch {
    /* private browsing or storage full: the session still works, it just won't survive a reload */
  }
}

export function clearAuth(): void {
  state.token = null;
  state.user = null;
  state.ready = true;
  try {
    localStorage.removeItem(TOKEN_KEY);
  } catch {
    /* ignore */
  }
}

/** Called once at app startup: if a saved token exists, validate it with GET /api/auth/me. */
export async function initAuth(): Promise<void> {
  let saved: string | null = null;
  try {
    saved = localStorage.getItem(TOKEN_KEY);
  } catch {
    /* ignore */
  }
  if (!saved) {
    state.ready = true;
    return;
  }
  state.token = saved;
  try {
    const { authMe } = await import("./api");
    const user = await authMe();
    state.user = user;
    state.ready = true;
  } catch {
    // Token expired or invalid: clear it silently.
    clearAuth();
  }
}
