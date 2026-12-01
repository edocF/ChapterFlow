import { afterEach, expect, it, vi } from "vitest";
import { liveCompanionReply, restoreLiveCompanion, stopLiveCompanion } from "./live-companion";

class Events {
  static current: Events;
  static instances: Events[] = [];
  readyState = 1;
  onerror: (() => void) | null = null;
  listeners = new Map<string, (event: { data: string }) => void>();
  constructor(public url: string) { Events.current = this; Events.instances.push(this); }
  addEventListener(name: string, callback: (event: { data: string }) => void) { this.listeners.set(name, callback); }
  close() { this.readyState = 2; }
  receive(name: string, data: Record<string, unknown>) { this.listeners.get(name)?.({ data: JSON.stringify(data) }); }
}

const input = { taskId: "task", chapterId: "chapter", messageId: "message", text: "why?", context: { chapter: "text" } };
const turn = (status = "running", result: string | null = null) => ({
  turn_id: "turn-1", session_key: "session", status, result,
  events_url: "/turns/turn-1/events", result_url: "/turns/turn-1", cancel_url: "/turns/turn-1/cancel",
});
const response = (data: unknown, status = 200) => new Response(JSON.stringify(data), { status });
const tick = () => new Promise((resolve) => setTimeout(resolve, 0));

afterEach(() => { vi.unstubAllGlobals(); sessionStorage.clear(); Events.instances = []; });

it("uses native ChapterFlow HTTP/SSE and treats the result as authoritative", async () => {
  vi.stubGlobal("EventSource", Events);
  const fetcher = vi.fn().mockResolvedValueOnce(response(turn(), 202))
    .mockResolvedValueOnce(response(turn("completed", "Final answer")));
  vi.stubGlobal("fetch", fetcher);
  const delta = vi.fn();
  const result = liveCompanionReply(input, delta);
  await tick();
  expect(fetcher.mock.calls[0][0]).toBe("/turns");
  const body = JSON.parse(fetcher.mock.calls[0][1].body);
  expect(body.session_key).toMatch(/^chapterflow:companion:/);
  expect(body.message).toContain("why?");
  expect(body.message).toContain('"chapter":"text"');
  expect(Events.current.url).toBe("/turns/turn-1/events");
  Events.current.receive("message", { text: "Working", seq: 1 });
  Events.current.receive("message", { text: "duplicate", seq: 1 });
  expect(delta).toHaveBeenLastCalledWith("Working");
  Events.current.receive("turn_finished", { status: "completed", seq: 2 });
  expect(await result).toEqual({ status: "complete", text: "Final answer", anchor: null });
  expect(Events.current.readyState).toBe(2);
});

it("cancels the server turn through the native endpoint", async () => {
  vi.stubGlobal("EventSource", Events);
  const fetcher = vi.fn().mockResolvedValueOnce(response(turn(), 202))
    .mockResolvedValueOnce(response({ cancelled: true, turn: turn("cancelled") }));
  vi.stubGlobal("fetch", fetcher);
  const result = liveCompanionReply(input);
  await tick();
  Events.current.receive("message", { text: "Partial", seq: 1 });
  stopLiveCompanion("task", "chapter");
  expect(await result).toEqual({ status: "interrupted", text: "Partial" });
  expect(fetcher.mock.calls[1]).toEqual(["/turns/turn-1/cancel", expect.objectContaining({ method: "POST" })]);
});

it("restores a retained turn without posting the input again", async () => {
  vi.stubGlobal("EventSource", Events);
  sessionStorage.setItem("chapterflow.agent.task.chapter", JSON.stringify({ sessionKey: "session",
    turnId: "turn-1", messageId: "message", text: "why?", history: [
      { id: "message", role: "user", content: "why?", submissionId: "message" },
    ] }));
  const fetcher = vi.fn().mockResolvedValueOnce(response(turn()))
    .mockResolvedValueOnce(response(turn("completed", "Recovered")));
  vi.stubGlobal("fetch", fetcher);
  const update = vi.fn();
  const dispose = restoreLiveCompanion("task", "chapter", update);
  await tick();
  expect(update.mock.lastCall?.[1]).toBe(true);
  Events.current.receive("turn_finished", { status: "completed", seq: 2 });
  await tick();
  expect(update.mock.lastCall?.[0].at(-1)).toMatchObject({ role: "assistant", content: "Recovered" });
  expect(fetcher.mock.calls.every((call) => !call[1]?.method)).toBe(true);
  dispose();
});

it("resumes a failed checkpoint on explicit retry without resending its message", async () => {
  vi.stubGlobal("EventSource", Events);
  sessionStorage.setItem("chapterflow.agent.task.chapter", JSON.stringify({ sessionKey: "session",
    turnId: "old", messageId: "message", text: "why?", history: [] }));
  const fetcher = vi.fn().mockResolvedValueOnce(response(turn("failed")))
    .mockResolvedValueOnce(response(turn(), 202))
    .mockResolvedValueOnce(response(turn("completed", "Resumed")));
  vi.stubGlobal("fetch", fetcher);
  const result = liveCompanionReply({ ...input, retry: true });
  await tick();
  expect(JSON.parse(fetcher.mock.calls[1][1].body)).toEqual({ session_key: "session", resume: true });
  Events.current.receive("turn_finished", { seq: 1 });
  expect(await result).toEqual({ status: "complete", text: "Resumed", anchor: null });
});

it("does not start a second turn for duplicate pending input", async () => {
  vi.stubGlobal("EventSource", Events);
  const fetcher = vi.fn().mockResolvedValueOnce(response(turn(), 202))
    .mockResolvedValueOnce(response(turn("completed", "Once")));
  vi.stubGlobal("fetch", fetcher);
  const first = liveCompanionReply(input);
  const second = liveCompanionReply(input);
  await tick();
  Events.current.receive("turn_finished", { seq: 1 });
  expect(await first).toEqual(await second);
  expect(fetcher.mock.calls.filter((call) => call[1]?.method === "POST")).toHaveLength(1);
});

it("reports an unavailable gateway without opening a progress stream", async () => {
  vi.stubGlobal("EventSource", Events);
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(response({}, 503)));
  expect(await liveCompanionReply(input)).toEqual({ status: "failed" });
  expect(Events.instances).toHaveLength(0);
});

it("honors stop while the start response is still in flight", async () => {
  vi.stubGlobal("EventSource", Events);
  let accept!: (value: Response) => void;
  const fetcher = vi.fn().mockReturnValueOnce(new Promise<Response>((resolve) => { accept = resolve; }))
    .mockResolvedValueOnce(response({ turn: turn("cancelled") }));
  vi.stubGlobal("fetch", fetcher);
  const result = liveCompanionReply(input);
  stopLiveCompanion("task", "chapter");
  accept(response(turn(), 202));
  await tick();
  expect(fetcher.mock.calls[1]?.[0]).toBe("/turns/turn-1/cancel");
  Events.current.receive("turn_finished", { seq: 2 });
  expect(await result).toEqual({ status: "failed" });
});

it("rebuilds replayed progress instead of appending it twice on restore", async () => {
  vi.stubGlobal("EventSource", Events);
  sessionStorage.setItem("chapterflow.agent.task.chapter", JSON.stringify({ sessionKey: "session",
    turnId: "turn-1", messageId: "message", text: "why?", history: [
      { id: "message", role: "user", content: "why?" },
      { id: "message:assistant", role: "assistant", content: "Partial" },
    ] }));
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(response(turn())));
  const update = vi.fn();
  const dispose = restoreLiveCompanion("task", "chapter", update);
  await tick();
  Events.current.receive("message", { seq: 1, text: "Partial" });
  expect(update.mock.lastCall?.[0].at(-1).content).toBe("Partial");
  dispose();
});

it("reserves a chapter while restoring so an old response cannot overwrite a new turn", async () => {
  sessionStorage.setItem("chapterflow.agent.task.chapter", JSON.stringify({ sessionKey: "session",
    turnId: "old", messageId: "old-message", text: "old question", history: [] }));
  let restored!: (value: Response) => void;
  const fetcher = vi.fn().mockReturnValueOnce(new Promise<Response>((resolve) => { restored = resolve; }))
    .mockResolvedValue(response(turn(), 202));
  vi.stubGlobal("fetch", fetcher);
  const update = vi.fn();
  const dispose = restoreLiveCompanion("task", "chapter", update);
  const submission = liveCompanionReply(input);
  await tick();
  expect(fetcher.mock.calls).toHaveLength(1);
  expect(await submission).toEqual({ status: "failed" });
  restored(response(turn("completed", "Old answer")));
  await tick();
  expect(update.mock.lastCall?.[1]).toBe(false);
  dispose();
});

it("starts fresh work in the same conversation when retrying a cancelled turn", async () => {
  vi.stubGlobal("EventSource", Events);
  sessionStorage.setItem("chapterflow.agent.task.chapter", JSON.stringify({ sessionKey: "session",
    turnId: "old", messageId: "message", text: "why?", history: [] }));
  const fetcher = vi.fn().mockResolvedValueOnce(response(turn("cancelled")))
    .mockResolvedValueOnce(response(turn(), 202))
    .mockResolvedValueOnce(response(turn("completed", "Retried answer")));
  vi.stubGlobal("fetch", fetcher);
  const result = liveCompanionReply({ ...input, retry: true });
  await tick();
  const body = JSON.parse(fetcher.mock.calls[1][1].body);
  expect(body.session_key).toBe("session");
  expect(body.message).toContain("why?");
  expect(body.resume).not.toBe(true);
  Events.current.receive("turn_finished", { seq: 1 });
  expect(await result).toMatchObject({ status: "complete", text: "Retried answer" });
});

it("reconciles an accepted turn when the start response is lost instead of executing twice", async () => {
  vi.stubGlobal("EventSource", Events);
  let sessionKey = "";
  const fetcher = vi.fn().mockImplementationOnce(async (_url, options) => {
    sessionKey = JSON.parse(options.body).session_key;
    throw new TypeError("connection lost after acceptance");
  }).mockImplementationOnce(async () => response([{ ...turn(), session_key: sessionKey }]))
    .mockResolvedValueOnce(response(turn("completed", "Executed once")));
  vi.stubGlobal("fetch", fetcher);
  const result = liveCompanionReply(input);
  await tick();
  expect(Events.instances).toHaveLength(1);
  Events.current.receive("turn_finished", { seq: 1 });
  expect(await result).toMatchObject({ status: "complete", text: "Executed once" });
  expect(fetcher.mock.calls.filter((call) => call[1]?.method === "POST")).toHaveLength(1);
});
