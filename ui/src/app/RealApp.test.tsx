import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { App } from "./App";
import { book, bookId, chapter, chapterSummary, FakeEvents, messagePage, response, turn } from "../test/transport-fakes";

afterEach(() => { vi.unstubAllGlobals(); FakeEvents.instances = []; window.history.replaceState(null, "", "/"); });

it("generates autonomously in chat, reads a formal chapter, hides legacy choices, and restores without POST", async () => {
  let generated = false, running = false;
  const fetcher = vi.fn().mockImplementation(async (url: string, init?: RequestInit) => {
    if (url.endsWith("/turns") && init?.method === "POST") { running = true; return response(turn(), 202); }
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
  expect(screen.queryByRole("region", { name: "哪种情况会等待？" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "学习记录" })).not.toBeInTheDocument();
  expect(fetcher.mock.calls.some(([url]) => url.includes("/events") || url.includes("/learning-feedback"))).toBe(false);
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
