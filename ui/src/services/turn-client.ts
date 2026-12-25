import { z } from "zod";
import { HttpError, ProtocolError, request } from "./http";

export const todos = z.array(z.object({ content: z.string(), status: z.enum(["pending", "in_progress", "completed"]) })).nullish();
const turnSchema = z.object({ turn_id: z.string().min(1), session_key: z.string().optional(), todos,
  status: z.enum(["running", "completed", "failed", "cancelled", "waiting"]), result: z.string().nullable().optional().default(null),
  error: z.string().nullable().optional(), dropped_progress: z.number().optional() });
export type Turn = z.infer<typeof turnSchema>;
export function parseTurn(value: unknown): Turn {
  const parsed = turnSchema.safeParse(value);
  if (!parsed.success) throw new ProtocolError();
  return parsed.data;
}
export const getTurn = async (id: string, signal?: AbortSignal) => parseTurn(await request(`/turns/${encodeURIComponent(id)}`, { signal }));
export const listTurns = async (signal?: AbortSignal) => {
  const value = await request("/turns", { signal });
  if (!Array.isArray(value)) throw new ProtocolError();
  return value.map(parseTurn);
};
export const startTurn = async (url: string, body: object) => parseTurn(await request(url, { method: "POST", body: JSON.stringify(body) }));
export async function cancelTurn(id: string): Promise<{ cancelled: boolean; turn: Turn }> {
  const result = await request<{ cancelled: boolean; turn: unknown }>(`/turns/${encodeURIComponent(id)}/cancel`, { method: "POST" });
  if (typeof result.cancelled !== "boolean") throw new ProtocolError();
  return { cancelled: result.cancelled, turn: parseTurn(result.turn) };
}

const eventKinds = ["turn_started", "model_started", "message", "sandbox_preparing", "tool_started", "tool_finished",
  "todo/write", "research_step", "stage_started", "stage_finished", "book_validating", "book_saving", "book_saved",
  "user_input_requested", "turn_finished"] as const;
const eventSchema = z.object({
  seq: z.number().int().nonnegative(), turn_id: z.string().optional(),
  todos,
  text: z.string().default(""), tool_name: z.string().default(""), tool_call_id: z.string().default(""),
  parent_call_id: z.string().default(""), stage: z.string().default(""), actor: z.string().default(""),
  detail: z.string().default(""), success: z.boolean().nullable().optional(),
  occurred_at: z.string().optional(), status: turnSchema.shape.status.nullable().optional(),
});
export type TurnEvent = z.infer<typeof eventSchema> & { kind: typeof eventKinds[number]; received_at: number };

export type TurnObserver = {
  progress: (text: string) => void;
  finish: (turn: Turn) => void;
  lost: (error?: unknown) => void;
  connection?: (connected: boolean) => void;
  question?: () => void;
  event?: (event: TurnEvent) => void;
};

/** One subscription owns one replay buffer/cursor. Disposing never cancels the Turn. */
export function watchTurn(id: string, observer: TurnObserver, signal?: AbortSignal): () => void {
  const source = new EventSource(`/turns/${encodeURIComponent(id)}/events`);
  let seen = -1, checking = false, closed = false, terminalSeen = false, transportFailed = false;
  const close = () => { closed = true; source.close(); signal?.removeEventListener("abort", close); };
  const lost = (error: unknown) => { if (!closed) { close(); observer.lost(error); } };
  const check = async () => {
    if (checking || closed) return;
    checking = true;
    try {
      const turn = await getTurn(id, signal);
      // A fast status GET must not close a healthy stream before its replay arrives.
      if (!closed && turn.status !== "running" && (terminalSeen || transportFailed || source.readyState === 2)) { close(); observer.finish(turn); }
    } catch (error) {
      if (!closed && (source.readyState === 2 || error instanceof HttpError && error.status === 404 || error instanceof ProtocolError)) lost(error);
      else if (!closed) observer.connection?.(false);
    } finally { checking = false; }
  };
  for (const kind of eventKinds) source.addEventListener(kind, (event) => {
    if (closed) return;
    try {
      const raw: unknown = JSON.parse((event as MessageEvent).data);
      // Older endpoints used empty terminal notifications; status still comes from GET.
      if (kind === "turn_finished") { terminalSeen = true; void check(); }
      if (kind === "user_input_requested") observer.question?.();
      const parsed = eventSchema.safeParse(raw);
      if (!parsed.success) { if (kind === "turn_finished" || kind === "user_input_requested") return; throw new ProtocolError(); }
      const data = parsed.data;
      if (data.turn_id && data.turn_id !== id) throw new ProtocolError();
      if (data.seq <= seen) return;
      seen = data.seq;
      observer.event?.({ ...data, kind, received_at: Date.now() });
      if (kind === "message") observer.progress(data.text);
    } catch (error) { lost(error); }
  });
  source.addEventListener("stream_gap", () => { void check(); });
  source.onopen = () => { if (!closed) { transportFailed = false; observer.connection?.(true); void check(); } };
  source.onerror = () => { if (!closed) { transportFailed = true; observer.connection?.(false); void check(); } };
  signal?.addEventListener("abort", close, { once: true });
  if (signal?.aborted) close();
  return close;
}
