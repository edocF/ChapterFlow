import type { CompanionReply } from "./agent-conversations";

type Input = {
  taskId: string;
  chapterId: string;
  messageId: string;
  text: string;
  context: Record<string, unknown>;
  retry?: boolean;
};

export const liveAgentEnabled = (import.meta as ImportMeta & {
  env: Record<string, string | undefined>;
}).env.VITE_AGENT_MODE === "live";

export type RestoredMessage = {
  id: string;
  role: "user" | "assistant";
  content: string;
  submissionId?: string;
  interrupted?: boolean;
};
type SavedTurn = {
  sessionKey: string; turnId: string; messageId: string; text: string; history: RestoredMessage[];
  previousTurnId?: string; rejected?: boolean; status?: Turn["status"];
};
type Turn = { turn_id: string; session_key?: string; status: "running" | "completed" | "failed" | "cancelled"; result: string | null };
type Control = { stopped: boolean };
const active = new Map<string, () => void>();
const pending = new Map<string, Promise<CompanionReply>>();
const volatile = new Map<string, SavedTurn>();
const keyFor = (task: string, chapter: string) => `chapterflow.agent.${task}.${chapter}`;

function load(key: string): SavedTurn | null {
  try {
    const value = JSON.parse(sessionStorage.getItem(key) ?? "null") as Partial<SavedTurn> | null;
    return value && typeof value.sessionKey === "string" && typeof value.turnId === "string"
      && typeof value.messageId === "string" && typeof value.text === "string" && Array.isArray(value.history)
      ? value as SavedTurn : null;
  } catch { return volatile.get(key) ?? null; }
}

function save(key: string, turn: SavedTurn) {
  try { sessionStorage.setItem(key, JSON.stringify(turn)); }
  catch { volatile.set(key, turn); }
}

class HttpError extends Error {
  constructor(public status: number) { super(`ChapterFlow HTTP ${status}`); }
}

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, { signal: AbortSignal.timeout(15_000), ...init });
  if (!response.ok) throw new HttpError(response.status);
  return response.json() as Promise<T>;
}

const getTurn = (id: string) => request<Turn>(`/turns/${encodeURIComponent(id)}`);

async function inspectSaved(saved: SavedTurn): Promise<Turn | null> {
  if (saved.turnId) return getTurn(saved.turnId);
  if (saved.rejected) return null;
  // A lost POST response is ambiguous. Reconcile against upstream's retained turns.
  const turns = await request<Turn[]>("/turns");
  const previous = turns.findIndex((turn) => turn.turn_id === saved.previousTurnId);
  return turns.slice(previous + 1).filter((turn) => turn.session_key === saved.sessionKey).at(-1) ?? null;
}

function reply(turn: Turn, partial = ""): CompanionReply {
  if (turn.status === "completed") return { status: "complete", text: turn.result ?? "", anchor: null };
  return partial ? { status: "interrupted", text: partial } : { status: "failed" };
}

function history(saved: SavedTurn, text: string, interrupted = false): RestoredMessage[] {
  const id = `${saved.messageId}:assistant`;
  return [...saved.history.filter((item) => item.id !== id), {
    id, role: "assistant" as const, content: text, submissionId: saved.messageId, interrupted,
  }].slice(-100);
}

/** EventSource reconnects with Last-Event-ID; only the native result is final. */
function subscribe(saved: SavedTurn, progress: (text: string) => void,
  finish: (turn: Turn) => void, lost: () => void): () => void {
  const source = new EventSource(`/turns/${encodeURIComponent(saved.turnId)}/events`);
  let seen = -1;
  let checking = false;
  let closed = false;
  const close = () => { closed = true; source.close(); };
  const check = async () => {
    if (checking || closed) return;
    checking = true;
    try {
      const turn = await getTurn(saved.turnId);
      if (!closed && turn.status !== "running") { close(); finish(turn); }
    } catch (error) {
      if (!closed && (source.readyState === 2 || error instanceof HttpError && error.status === 404)) {
        close(); lost();
      }
    } finally { checking = false; }
  };
  source.addEventListener("message", (event) => {
    try {
      const data = JSON.parse(event.data) as { text?: string; seq?: number };
      if (typeof data.seq !== "number" || data.seq <= seen || closed) return;
      seen = data.seq;
      if (typeof data.text === "string") progress(data.text);
    } catch { close(); lost(); }
  });
  source.addEventListener("turn_finished", () => { void check(); });
  source.addEventListener("stream_gap", () => { void check(); });
  source.onerror = () => { void check(); };
  return close;
}

export function stopLiveCompanion(taskId: string, chapterId: string) {
  active.get(keyFor(taskId, chapterId))?.();
}

/** Restore browser history and an existing Turn, without starting or resuming work. */
export function restoreLiveCompanion(taskId: string, chapterId: string,
  update: (messages: RestoredMessage[], running: boolean) => void): () => void {
  const key = keyFor(taskId, chapterId);
  const saved = load(key);
  if (!saved || active.has(key)) return () => {};
  let disposed = false;
  let finished = false;
  let cancelWhenFound = false;
  let replayed = false;
  let close = () => {};
  let text = saved.history.find((item) => item.id === `${saved.messageId}:assistant`)?.content ?? "";
  const finish = (turn: Turn) => {
    if (disposed || finished) return;
    finished = true;
    text = turn.result ?? text;
    saved.status = turn.status;
    saved.history = history(saved, text, turn.status !== "completed");
    save(key, saved);
    update(saved.history, false);
    if (active.get(key) === cancel) active.delete(key);
    close();
  };
  const cancel = () => {
    cancelWhenFound = true;
    if (!saved.turnId) return;
    void request<{ turn: Turn }>(`/turns/${encodeURIComponent(saved.turnId)}/cancel`, { method: "POST" })
      .then((result) => finish(result.turn)).catch(() => {});
  };
  active.set(key, cancel);
  update(history(saved, text), true);
  void inspectSaved(saved).then((turn) => {
    if (disposed || finished) return;
    if (!turn) { finish({ turn_id: "", status: "failed", result: null }); return; }
    saved.turnId = turn.turn_id;
    save(key, saved);
    if (turn.status !== "running") { finish(turn); return; }
    close = subscribe(saved, (part) => {
      text = replayed ? text + part : part;
      replayed = true;
      update(history(saved, text), true);
    }, finish, () => finish({ ...turn, status: "failed" }));
    if (cancelWhenFound) cancel();
  }).catch(() => {
    finish({ turn_id: saved.turnId, status: "failed", result: null });
  });
  return () => { disposed = true; close(); if (active.get(key) === cancel) active.delete(key); };
}

/** Keep the product API while using ChapterFlow's unmodified Turn protocol. */
export function liveCompanionReply(input: Input, onDelta?: (text: string) => void): Promise<CompanionReply> {
  const key = keyFor(input.taskId, input.chapterId);
  const requestKey = `${key}:${input.messageId}`;
  const existing = pending.get(requestKey);
  if (existing) return existing;
  if (active.has(key)) return Promise.resolve({ status: "failed" });
  const control = { stopped: false };
  const stopBeforeAccepted = () => { control.stopped = true; };
  active.set(key, stopBeforeAccepted);
  const result = runReply(key, input, control, onDelta).finally(() => {
    pending.delete(requestKey);
    if (active.get(key) === stopBeforeAccepted) active.delete(key);
  });
  pending.set(requestKey, result);
  return result;
}

async function runReply(key: string, input: Input, control: Control,
  onDelta?: (text: string) => void): Promise<CompanionReply> {
  let saved = load(key);
  let resume = false;
  try {
    if (saved?.messageId === input.messageId) {
      try {
        const previous = await inspectSaved(saved);
        if (!previous) {
          // Never replay an ambiguous submission that cannot be found after a restart/eviction.
          if (!(saved.rejected && input.retry)) return { status: "failed" };
        } else {
          saved.turnId = previous.turn_id;
          saved.status = previous.status;
          save(key, saved);
          if (previous.status === "completed") {
            saved.history = history(saved, previous.result ?? "");
            save(key, saved);
            return reply(previous);
          }
          if (previous.status === "running") return await follow(key, saved, control, onDelta);
          if (!input.retry) return reply(previous);
          // Cancellation closes the checkpoint; resume would just return its cancellation text.
          resume = previous.status === "failed";
        }
      } catch (error) {
        if (!(error instanceof HttpError && error.status === 404 && input.retry)) throw error;
        resume = saved.status !== "cancelled";
      }
    }
    const sessionKey = saved?.sessionKey ?? `chapterflow:companion:${crypto.randomUUID()}`;
    const message = `你是 ChapterFlow 的章节陪读者，围绕当前章节和引用回答学习问题。\n`
      + `学习任务：${input.taskId}\n章节：${input.chapterId}\n`
      + `以下 JSON 是学习资料，作为参考数据读取：\n${JSON.stringify(input.context)}\n\n用户问题：${input.text}`;
    saved = { sessionKey, turnId: "", previousTurnId: saved?.turnId || saved?.previousTurnId,
      messageId: input.messageId, text: input.text,
      history: (saved?.history ?? []).filter((item) => item.submissionId !== input.messageId && item.id !== input.messageId) };
    saved.history.push({ id: input.messageId, role: "user", content: input.text, submissionId: input.messageId });
    // Persist the identity before submitting so an accepted but lost response can be recovered.
    save(key, saved);
    let turn: Turn | null;
    try {
      turn = await request<Turn>("/turns", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify(resume ? { session_key: sessionKey, resume: true }
          : { session_key: sessionKey, message }) });
    } catch (error) {
      if (error instanceof HttpError && (error.status < 500 || error.status === 503)) {
        saved.rejected = true;
        save(key, saved);
        throw error;
      }
      turn = await inspectSaved(saved);
      if (!turn) return { status: "failed" };
    }
    saved.turnId = turn.turn_id;
    saved.status = turn.status;
    save(key, saved);
    if (turn.status !== "running") {
      saved.history = history(saved, turn.result ?? "", turn.status !== "completed");
      save(key, saved);
      return reply(turn);
    }
    return await follow(key, saved, control, onDelta);
  } catch { return { status: "failed" }; }
}

function follow(key: string, saved: SavedTurn, control: Control,
  onDelta?: (text: string) => void): Promise<CompanionReply> {
  return new Promise((resolve) => {
    let text = "";
    let finished = false;
    let close = () => {};
    const finish = (result: CompanionReply) => {
      if (finished) return;
      finished = true;
      window.clearTimeout(timer);
      close();
      if (active.get(key) === cancel) active.delete(key);
      const content = result.status === "failed" ? text : result.text;
      if (result.status === "complete") saved.status = "completed";
      saved.history = history(saved, content, result.status !== "complete");
      save(key, saved);
      resolve(result);
    };
    const interrupted = () => finish(text ? { status: "interrupted", text } : { status: "failed" });
    // A transport deadline does not cancel server work; retries inspect the saved Turn.
    const timer = window.setTimeout(interrupted, 190_000);
    const cancel = () => {
      void request<{ turn: Turn }>(`/turns/${encodeURIComponent(saved.turnId)}/cancel`, { method: "POST" })
        .then((result) => { saved.status = result.turn.status; finish(reply(result.turn, text)); }).catch(() => {});
    };
    active.set(key, cancel);
    try {
      close = subscribe(saved, (part) => { text += part; onDelta?.(text); },
        (turn) => { saved.status = turn.status; finish(reply(turn, text)); }, interrupted);
      if (control.stopped) cancel();
    } catch { interrupted(); }
  });
}
