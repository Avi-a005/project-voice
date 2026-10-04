const KEY = "pv.activeWorkspace";

/** Remembered workspace selection (per browser). Storage may be unavailable. */
export function readStoredWorkspace(): string | null {
  try {
    return window.localStorage.getItem(KEY);
  } catch {
    return null;
  }
}

export function storeWorkspace(id: string): void {
  try {
    window.localStorage.setItem(KEY, id);
  } catch {
    // Non-critical: selection falls back to the first workspace.
  }
}
