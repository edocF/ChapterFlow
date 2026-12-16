import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { App } from "./App";
import { book, bookId, chapter, chapterSummary, FakeEvents, messagePage, response, turn } from "../test/transport-fakes";

afterEach(() => { vi.unstubAllGlobals(); FakeEvents.instances = []; window.history.replaceState(null, "", "/"); });

it("generates autonomously in chat, reads a formal chapter, retries the same answer batch and restores without POST", async () => {
  let generated = false, running = false, lostAck = true;
  const events: unknown[] = [];
  const fetcher = vi.fn().mockImplementation(async (url: string, init?: RequestInit) => {
    if (url.endsWith("/turns") && init?.method === "POST") { running = true; return response(turn(), 202); }
    if (url.endsWith("/events") && init?.method === "POST") {
      const batch = JSON.parse(init.body as string);
      if (lostAck) { events.push(...batch.events); lostAck = false; throw new TypeError("ack lost"); }
      return response({ input_id: batch.input_id, accepted_event_ids: batch.events.map((item: { event_id: string }) => item.event_id), inserted_count: 0, replayed: true });
    }
    if (url.includes("/events?")) return response({ events: events.map((item, index) => ({ ...(item as object), seq: index + 1, received_at: "2026-12-03T00:00:00Z" })), next_after: events.length });
    if (url.endsWith("/messages")) return response(generated ? { messages: [{ message_id: "answer", role: "assistant", content: "书已生成。" }], next_before: null } : messagePage);
    if (url.endsWith("/execution")) return response({ turn: running ? turn() : null, pending: false, can_resume: false });
    if (url.includes("/chapters/")) return response(chapter);
    if (url.startsWith("/turns/")) { generated = true; running = false; return response(turn("completed", "书已生成。")); }
    if (url === "/books") return response({ books: [book], warnings: [] });
    return response({ ...book, chapters: generated ? [chapterSummary] : [], book_revision: generated ? 1 : 0 });
  });
  vi.stubGlobal("fetch", fetcher); vi.stubGlobal("EventSource", FakeEvents);
  const user = userEvent.setup();
  const page = render(<App />);
  await user.click(await screen.findByRole("button", { name: book.title }));
  expect(window.location.hash).toContain(bookId);
  await user.type(await screen.findByRole("textbox", { name: "给 Livingbook 的消息" }), "我想从基础原理开始学，可以直接帮我成书");
  await user.click(screen.getByRole("button", { name: "发送" }));
  await waitFor(() => expect(FakeEvents.instances.length).toBe(1));
  act(() => FakeEvents.instances[0].receive("todo/write", {
    seq: 0, turn_id: turn().turn_id, todos: [{ content: "核对资料", status: "in_progress" }],
  }));
  expect(await screen.findByText("1 进行中")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: /待办事项/ }));
  expect(screen.getByText("核对资料")).toBeVisible();
  act(() => {
    generated = true;
    FakeEvents.instances[0].receive("book_saved", { seq: 1, success: true });
    FakeEvents.instances[0].receive("turn_finished", { seq: 2, status: "completed" });
  });
  expect(await screen.findByRole("heading", { name: chapter.title, level: 1 })).toBeInTheDocument();
  expect(screen.getByText("CHAPTER 01")).toBeInTheDocument();
  const question = screen.getByRole("region", { name: "哪种情况会等待？" });
  await user.click(within(question).getByRole("radio", { name: "网络请求" }));
  await user.click(within(question).getByRole("button", { name: "提交答案" }));
  expect(await screen.findByText(/尚未同步到书库/)).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "重试同步" }));
  await screen.findByText("作答和反馈已同步");
  const batches = fetcher.mock.calls.filter((call) => call[0].endsWith("/events") && call[1]?.method === "POST").map((call) => JSON.parse(call[1]!.body as string));
  expect(batches).toHaveLength(2); expect(batches[0]).toEqual(batches[1]);
  expect(batches[0].events[0]).toMatchObject({ chapter_id: chapter.chapter_id, chapter_version: 1, type: "answer_submitted" });
  expect(events).toHaveLength(1);
  await user.click(screen.getByRole("button", { name: "学习记录" }));
  expect(await screen.findByRole("heading", { name: "已保存的学习记录" })).toBeInTheDocument();
  page.unmount(); fetcher.mockClear();
  render(<App />);
  await screen.findByRole("heading", { name: chapter.title, level: 1 });
  expect(fetcher.mock.calls.every((call) => !call[1]?.method)).toBe(true);
});

it("keeps the demo explicitly reachable without replacing the real library", async () => {
  vi.stubGlobal("fetch", vi.fn().mockImplementation(async () => response({ books: [], warnings: [] })));
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "体验演示" }));
  // The first visit includes Vite's cold transform of the lazily imported demo.
  expect(await screen.findByRole("button", { name: "需求曲线" }, { timeout: 4000 })).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "返回真实书架" }));
  expect(await screen.findByRole("button", { name: "创建第一本书" })).toBeInTheDocument();
});
