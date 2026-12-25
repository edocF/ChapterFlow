import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { BookWorkspace } from "./BookWorkspace";
import { book, bookId, chapter, chapterSummary, FakeEvents, messagePage, response, tick, turn } from "../test/transport-fakes";

afterEach(() => { vi.unstubAllGlobals(); FakeEvents.instances = []; });

it("shows live model, tool and save stages and refreshes automatically when book_saved fires", async () => {
  let completed = false, saved = false;
  vi.stubGlobal("EventSource", FakeEvents);
  vi.stubGlobal("fetch", vi.fn().mockImplementation(async (url: string) => {
    if (url.endsWith("/messages")) return response(messagePage);
    if (url.endsWith("/execution")) return response({ turn: turn(completed ? "completed" : "running"), pending: false, can_resume: false });
    if (url.includes("/chapters/")) return response(chapter);
    if (url.startsWith("/turns/")) return response(turn(completed ? "completed" : "running"));
    return response({ ...book, chapters: saved ? [chapterSummary] : [], book_revision: saved ? 1 : 0 });
  }));
  render(<BookWorkspace bookId={bookId} onHome={() => {}} onSelectChapter={() => {}} />);
  await screen.findByRole("button", { name: "停止执行" });
  const source = FakeEvents.instances[0];
  source.receive("model_started", { seq: 1 });
  await waitFor(() => expect(screen.getByRole("region", { name: "执行进度" })).toHaveTextContent("正在请求模型"));
  source.receive("tool_started", { seq: 2, tool_name: "write_file", tool_call_id: "w1", detail: "/workspace/work/chapters/01/chapter.json" });
  await screen.findByText("work/chapters/01/chapter.json");
  source.receive("tool_finished", { seq: 3, tool_name: "write_file", tool_call_id: "w1", success: false });
  await waitFor(() => expect(screen.getAllByText("写入文件 · 失败，待处理").length).toBeGreaterThan(0));
  source.receive("book_saving", { seq: 4 });
  await waitFor(() => expect(screen.getAllByText("正在保存书本").length).toBeGreaterThan(0));
  saved = true;
  source.receive("book_saved", { seq: 5, success: true });
  expect(await screen.findByRole("heading", { name: chapter.title, level: 1 })).toBeInTheDocument();
  completed = true;
  act(() => source.receive("turn_finished", { seq: 6, status: "completed" }));
  await screen.findByRole("button", { name: "发送" });
  expect(screen.getAllByText("书本已保存").length).toBeGreaterThan(0);
});

it("opens a zero-chapter book in a chat-first studio without a manual generate button", async () => {
  let active = false;
  const fetcher = vi.fn().mockImplementation(async (url: string, init?: RequestInit) => {
    if (init?.method === "POST") { active = true; return response(turn(), 202); }
    if (url.endsWith("/messages")) return response(messagePage);
    if (url.endsWith("/execution")) return response({ turn: active ? turn() : null, pending: false, can_resume: false });
    if (url.startsWith("/turns/")) return response(turn("completed", "完成"));
    return response(book);
  });
  vi.stubGlobal("fetch", fetcher); vi.stubGlobal("EventSource", FakeEvents);
  const user = userEvent.setup();
  render(<BookWorkspace bookId={bookId} onHome={() => {}} onSelectChapter={() => {}} />);
  expect(await screen.findByRole("region", { name: "Livingbook 对话" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "生成书本" })).not.toBeInTheDocument();
  expect(screen.queryByRole("heading", { name: "还没有章节" })).not.toBeInTheDocument();
  await user.type(screen.getByRole("textbox", { name: "给 Livingbook 的消息" }), "我想先聊聊");
  await user.click(screen.getByRole("button", { name: "发送" }));
  await waitFor(() => expect(FakeEvents.instances.length).toBe(1));
  expect(JSON.parse(fetcher.mock.calls.find((call) => call[1]?.method === "POST")![1]!.body as string)).toEqual({ message: "我想先聊聊" });
  active = false;
  act(() => FakeEvents.instances[0].receive("turn_finished", { seq: 1 }));
  await waitFor(() => expect(screen.getByRole("button", { name: "发送" })).toBeInTheDocument());
});

it("does not auto resume pending work or cancel work when leaving", async () => {
  const fetcher = vi.fn().mockImplementation(async (url: string) => response(url.endsWith("/messages") ? messagePage
    : url.endsWith("/execution") ? { turn: null, pending: true, can_resume: true } : book));
  vi.stubGlobal("fetch", fetcher);
  const page = render(<BookWorkspace bookId={bookId} onHome={() => {}} onSelectChapter={() => {}} />);
  expect(await screen.findByRole("button", { name: "恢复执行" })).toBeInTheDocument();
  expect(fetcher.mock.calls.every((call) => !call[1]?.method)).toBe(true);
  page.unmount(); await tick();
  expect(fetcher.mock.calls.every((call) => !call[1]?.method)).toBe(true);
});

it("keeps the left sidebar reader-focused without Agent-internal notes and renders goal as Markdown", async () => {
  const publishedWithNotes = {
    ...book,
    goal: "**核心目标**\n\n- 掌握调度机制",
    chapters: [chapterSummary],
    book_revision: 1,
    warnings: [{ code: "file_invalid", path: "roadmap.md" }],
    nodes: [{ id: "intro", title: "内部节点", intent: "理解调度", notes: ["notes/async.md"] }],
  };
  const fetcher = vi.fn().mockImplementation(async (url: string) => response(
    url.includes("/chapters/") ? chapter
      : url.endsWith("/messages") ? messagePage
        : url.endsWith("/execution") ? { turn: null, pending: false, can_resume: false }
          : publishedWithNotes,
  ));
  vi.stubGlobal("fetch", fetcher);
  render(<BookWorkspace bookId={bookId} onHome={() => {}} onSelectChapter={() => {}} />);
  await screen.findByRole("heading", { name: chapter.title, level: 1 });
  const nav = screen.getByRole("navigation", { name: "书本目录" });
  expect(within(nav).queryByText("学习路线与 Note")).not.toBeInTheDocument();
  expect(within(nav).queryByRole("button", { name: "async.md" })).not.toBeInTheDocument();
  expect(within(nav).queryByText(/次保存/)).not.toBeInTheDocument();
  await userEvent.click(within(nav).getByText("学习目标"));
  expect(within(nav).getByText("核心目标").tagName).toBe("STRONG");
  expect(within(nav).getByText("掌握调度机制")).toBeInTheDocument();
});

it("continues a published tutorial without reading or submitting learning records", async () => {
  const fetcher = vi.fn().mockImplementation(async (url: string, init?: RequestInit) => {
    if (init?.method === "POST") return response(turn(), 202);
    if (url.includes("/chapters/")) return response(chapter);
    if (url.endsWith("/messages")) return response(messagePage);
    if (url.endsWith("/execution")) return response({ turn: null, pending: false, can_resume: false });
    return response({ ...book, chapters: [chapterSummary], book_revision: 1 });
  });
  vi.stubGlobal("fetch", fetcher);
  vi.stubGlobal("EventSource", FakeEvents);
  render(<BookWorkspace bookId={bookId} onHome={() => {}} onSelectChapter={() => {}} />);

  await screen.findByRole("heading", { name: chapter.title, level: 1 });
  expect(screen.queryByRole("button", { name: "学习记录" })).not.toBeInTheDocument();
  const next = await screen.findAllByRole("button", { name: "生成下一章" });
  await userEvent.click(next.at(-1)!);
  const postCall = fetcher.mock.calls.find((call) => call[1]?.method === "POST");
  expect(JSON.parse(postCall![1].body as string)).toEqual({
    message: "生成下一章",
    required_output: "book",
    chapter_action: "append_one",
    expected_book_revision: 1,
  });
  expect(fetcher.mock.calls.some(([url]) => /\/events\b|learning-feedback/.test(url))).toBe(false);
});

it("ignores an older recovery result arriving after a finished turn", async () => {
  let executionReads = 0;
  let late!: (value: Response) => void;
  vi.stubGlobal("EventSource", FakeEvents);
  vi.stubGlobal("fetch", vi.fn().mockImplementation(async (url: string) => {
    if (url.endsWith("/messages")) return response(messagePage);
    if (url.endsWith("/execution")) {
      executionReads++;
      if (executionReads === 2) return new Promise<Response>((resolve) => { late = resolve; });
      return response({ turn: turn(executionReads === 1 ? "running" : "completed"), pending: false, can_resume: false });
    }
    if (url.startsWith("/turns/")) return response(turn("completed", "已完成"));
    return response(book);
  }));
  render(<BookWorkspace bookId={bookId} onHome={() => {}} onSelectChapter={() => {}} />);
  await screen.findByRole("button", { name: "停止执行" });
  await userEvent.click(screen.getByRole("button", { name: "核对状态" }));
  act(() => FakeEvents.instances[0].receive("turn_finished", {}));
  await screen.findByRole("button", { name: "发送" });
  late(response({ turn: turn(), pending: false, can_resume: false }));
  await tick();
  expect(screen.queryByRole("button", { name: "停止执行" })).not.toBeInTheDocument();
});

it("shows execution failures inside the conversation pane while keeping the book readable", async () => {
  vi.stubGlobal("fetch", vi.fn().mockImplementation(async (url: string, init?: RequestInit) => {
    if (init?.method === "POST") return response({}, 503);
    if (url.includes("/chapters/")) return response(chapter);
    return response(url.endsWith("/messages") ? messagePage
      : url.endsWith("/execution") ? { turn: null, pending: false, can_resume: false }
        : { ...book, chapters: [chapterSummary], book_revision: 1 });
  }));
  render(<BookWorkspace bookId={bookId} onHome={() => {}} onSelectChapter={() => {}} />);
  await screen.findByRole("heading", { name: chapter.title, level: 1 });
  await userEvent.type(screen.getByRole("textbox", { name: "给 Livingbook 的消息" }), "继续聊聊");
  await userEvent.click(screen.getByRole("button", { name: "发送" }));
  const conversation = screen.getByRole("region", { name: "Livingbook 对话" });
  expect(await within(conversation).findByRole("alert")).toHaveTextContent("执行服务暂不可用");
  expect(screen.getByRole("heading", { name: chapter.title, level: 1 })).toBeInTheDocument();
});

it("loads earlier server messages and merges them by stable message identity", async () => {
  vi.stubGlobal("fetch", vi.fn().mockImplementation(async (url: string) => response(url.includes("before_message_id=")
    ? { messages: [{ message_id: "old", role: "user", content: "更早的问题" }, { message_id: "recent", role: "assistant", content: "最近的回答" }], next_before: null }
    : url.endsWith("/messages") ? { messages: [{ message_id: "recent", role: "assistant", content: "最近的回答" }], next_before: "recent" }
      : url.endsWith("/execution") ? { turn: null, pending: false, can_resume: false } : book)));
  render(<BookWorkspace bookId={bookId} onHome={() => {}} onSelectChapter={() => {}} />);
  await userEvent.click(await screen.findByRole("button", { name: "加载更早的对话" }));
  expect(await screen.findByText("更早的问题")).toBeInTheDocument();
  expect(screen.getAllByText("最近的回答")).toHaveLength(1);
  expect(screen.queryByRole("button", { name: "加载更早的对话" })).not.toBeInTheDocument();
});

it("triggers chapter authoring with required_output=book and renders live stage_started/stage_finished SSE events", async () => {
  let active = false;
  const fetcher = vi.fn().mockImplementation(async (url: string, init?: RequestInit) => {
    if (init?.method === "POST") { active = true; return response(turn(), 202); }
    if (url.endsWith("/messages")) return response(messagePage);
    if (url.endsWith("/execution")) return response({ turn: active ? turn() : null, pending: false, can_resume: false });
    if (url.startsWith("/turns/")) return response(turn(active ? "running" : "completed", "完成"));
    return response(book);
  });
  vi.stubGlobal("fetch", fetcher);
  vi.stubGlobal("EventSource", FakeEvents);
  const user = userEvent.setup();
  render(<BookWorkspace bookId={bookId} onHome={() => {}} onSelectChapter={() => {}} />);
  const btn = await screen.findByRole("button", { name: "开始生成第一章" });
  await user.click(btn);
  await waitFor(() => expect(FakeEvents.instances.length).toBe(1));
  const postCall = fetcher.mock.calls.find((call) => call[1]?.method === "POST");
  expect(JSON.parse(postCall![1]!.body as string)).toEqual({ message: "开始生成第一章", required_output: "book" });

  const source = FakeEvents.instances[0];
  act(() => source.receive("stage_started", { seq: 1, stage: "research", actor: "Researcher:primary_docs" }));
  await waitFor(() => {
    const progressRegion = screen.getByRole("region", { name: "执行进度" });
    expect(progressRegion).toHaveTextContent("阶段 1 · 资料调研");
    expect(progressRegion).toHaveTextContent("一手文档调研");
  });
  act(() => source.receive("stage_finished", { seq: 2, stage: "research", actor: "Researcher:primary_docs", success: true }));
  active = false;
  act(() => source.receive("turn_finished", { seq: 3, status: "completed" }));
  await screen.findByRole("button", { name: "开始生成第一章" });
});
