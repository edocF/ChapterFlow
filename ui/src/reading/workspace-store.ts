import type { WorkspaceState } from "./types";

const WORKSPACE_KEY = "chapterflow.workspace.v1";
const SCROLL_KEY = "chapterflow.scroll.v1";

export function loadWorkspaceRaw(): unknown {
  try {
    const raw = localStorage.getItem(WORKSPACE_KEY);
    if (!raw) return null;
    return JSON.parse(raw) as unknown;
  } catch {
    localStorage.removeItem(WORKSPACE_KEY);
    return null;
  }
}

export function saveWorkspace(state: WorkspaceState) {
  const persisted: WorkspaceState = {
    ...state,
    busyKey: null,
    feedbackBusy: false,
    focusComposer: false,
  };
  localStorage.setItem(WORKSPACE_KEY, JSON.stringify(persisted));
}

export function loadScroll(key: string) {
  try {
    const raw = localStorage.getItem(SCROLL_KEY);
    if (!raw) return 0;
    const parsed = JSON.parse(raw) as Record<string, unknown>;
    const value = parsed[key];
    return typeof value === "number" && Number.isFinite(value) && value > 0 ? value : 0;
  } catch {
    localStorage.removeItem(SCROLL_KEY);
    return 0;
  }
}

export function saveScroll(key: string, value: number) {
  try {
    const raw = localStorage.getItem(SCROLL_KEY);
    const parsed = raw ? JSON.parse(raw) as Record<string, number> : {};
    parsed[key] = value;
    localStorage.setItem(SCROLL_KEY, JSON.stringify(parsed));
  } catch {
    localStorage.removeItem(SCROLL_KEY);
  }
}
