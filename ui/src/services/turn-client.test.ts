import { afterEach, expect, it, vi } from "vitest";
import { request, HttpError } from "./http";
import { watchTurn, startTurn } from "./turn-client";
import { FakeEvents, response, tick, turn } from "../test/transport-fakes";

afterEach(() => { vi.unstubAllGlobals(); FakeEvents.instances = []; });

it("keeps a healthy completed stream open until its retained terminal events replay", async () => {
  vi.stubGlobal("EventSource", FakeEvents);
  vi.stubGlobal("fetch", vi.fn().mockImplementation(async () => response(turn("completed", "已保存"))));
  const event = vi.fn(), finish = vi.fn();
  const dispose = watchTurn("turn-1", { progress: vi.fn(), finish, lost: vi.fn(), event });
  const source = FakeEvents.instances[0];
  source.onopen?.();
  await tick();
  expect(finish).not.toHaveBeenCalled();
  source.receive("book_saved", { seq: 3, success: true });
  source.receive("turn_finished", { seq: 4, status: "completed" });
  await tick();
  expect(event.mock.calls.map(([item]) => item.kind)).toEqual(["book_saved", "turn_finished"]);
  expect(finish).toHaveBeenCalledTimes(1);
  dispose();
});

it("delivers ordered tool and completion events and preserves server details", async () => {
  vi.stubGlobal("EventSource", FakeEvents);
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(response(turn("completed", "已保存"))));
  const event = vi.fn();
  const dispose = watchTurn("turn-1", { progress: vi.fn(), finish: vi.fn(), lost: vi.fn(), event });
  const source = FakeEvents.instances[0];
  source.receive("model_started", { turn_id: "turn-1", seq: 1 });
  source.receive("tool_started", { turn_id: "turn-1", seq: 2, tool_name: "write_file", tool_call_id: "w1", detail: "/workspace/work/chapters/01/chapter.json" });
  source.receive("tool_started", { turn_id: "turn-1", seq: 2, tool_name: "write_file" });
  source.receive("tool_finished", { turn_id: "turn-1", seq: 3, tool_name: "write_file", tool_call_id: "w1", success: false, text: "File changed" });
  source.receive("research_step", { turn_id: "turn-1", seq: 4, parent_call_id: "ds1", stage: "worker_search", actor: "研究员 1", text: "检索：event loop", detail: "读到 2 篇正文", success: true });
  source.receive("book_saving", { turn_id: "turn-1", seq: 5 });
  source.receive("turn_finished", { turn_id: "turn-1", seq: 6, status: "completed" });
  await tick();
  expect(event.mock.calls.map(([entry]) => entry.kind)).toEqual(["model_started", "tool_started", "tool_finished", "research_step", "book_saving", "turn_finished"]);
  expect(event.mock.calls[1][0].detail).toContain("chapters/01");
  expect(event.mock.calls[2][0].success).toBe(false);
  expect(event.mock.calls[3][0]).toMatchObject({ parent_call_id: "ds1", stage: "worker_search", actor: "研究员 1" });
  dispose();
});

it("deduplicates progress, uses the real result and ignores callbacks after disposal", async () => {
  vi.stubGlobal("EventSource", FakeEvents);
  const fetcher = vi.fn().mockResolvedValue(response(turn("completed", "确认结果")));
  vi.stubGlobal("fetch", fetcher);
  const progress = vi.fn(), finish = vi.fn();
  const dispose = watchTurn("turn-1", { progress, finish, lost: vi.fn() });
  const stream = FakeEvents.instances[0];
  stream.receive("message", { seq: 1, text: "临时" });
  stream.receive("message", { seq: 1, text: "重复" });
  stream.receive("turn_finished", { seq: 2 });
  await tick();
  expect(progress).toHaveBeenCalledTimes(1);
  expect(finish).toHaveBeenCalledWith(expect.objectContaining({ result: "确认结果" }));
  dispose(); stream.receive("message", { seq: 3, text: "迟到" });
  expect(progress).toHaveBeenCalledTimes(1);
  expect(fetcher.mock.calls.every((call) => !call[1]?.method || call[1].method === "GET")).toBe(true);
});

it("reconciles a stream gap and reports lost retained turns without posting", async () => {
  vi.stubGlobal("EventSource", FakeEvents);
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(response({}, 404)));
  const lost = vi.fn();
  const dispose = watchTurn("turn-1", { progress: vi.fn(), finish: vi.fn(), lost });
  FakeEvents.instances[0].receive("stream_gap", {});
  await tick(); expect(lost).toHaveBeenCalledTimes(1); dispose();
});

it("preserves server error codes, caller cancellation and never retries a POST", async () => {
  const fetcher = vi.fn().mockResolvedValue(response({ detail: { code: "pending_execution" } }, 409));
  vi.stubGlobal("fetch", fetcher);
  await expect(startTurn("/books/one/turns", { message: "x" })).rejects.toMatchObject({ status: 409, code: "pending_execution" });
  expect(fetcher).toHaveBeenCalledTimes(1);
  const controller = new AbortController();
  fetcher.mockImplementation(async (_url, init) => { expect(init.signal.aborted).toBe(true); throw new DOMException("aborted", "AbortError"); });
  controller.abort();
  await expect(request("/books", { signal: controller.signal })).rejects.toMatchObject({ name: "AbortError" });
  expect(new HttpError(503).status).toBe(503);
});
