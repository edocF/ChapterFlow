import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { BookWorkspace } from "../../pages/BookWorkspace";
import { book, bookId, messagePage, response, turn } from "../../test/transport-fakes";

const questions = [{ id: "depth", header: "学习深度", question: "你希望学到什么程度？", options: [
  { label: "实用（推荐）", description: "围绕例子" }, { label: "原理", description: "深入机制" },
] }, { id: "background", header: "已有基础", question: "你已有怎样的基础？", options: [] }];
const question = { request_id: "request-1", tool_call_id: "call-1", questions };

afterEach(() => { vi.unstubAllGlobals(); localStorage.clear(); });

function setup(replayed = false, canResume = true) {
  let saved = false;
  const fetcher = vi.fn().mockImplementation(async (url: string, init?: RequestInit) => {
    if (url.endsWith("/answer")) { saved = true; return response({ request_id: question.request_id, saved: true, replayed }); }
    if (url.endsWith("/turns")) return response(turn("completed", "完成"));
    if (url.endsWith("/messages")) return response(saved ? { messages: [{ kind: "question", message_id: "q1", ...question, status: "answered", answers: { depth: { answers: ["原理"] }, background: { answers: ["写过脚本"] } } }], next_before: null } : messagePage);
    if (url.endsWith("/execution")) return response({ turn: null, pending: true, can_resume: saved && canResume, pending_question: saved ? null : question });
    return response(book);
  });
  vi.stubGlobal("fetch", fetcher);
  return fetcher;
}

it("shows multiple questions, allows custom answers and only resumes after first explicit save", async () => {
  const fetcher = setup();
  const user = userEvent.setup();
  render(<BookWorkspace bookId={bookId} onHome={() => {}} onSelectChapter={() => {}} />);
  expect(await screen.findByText("你希望学到什么程度？")).toBeInTheDocument();
  expect(screen.getByRole("textbox", { name: "给 Livingbook 的消息" })).toBeDisabled();
  expect(fetcher.mock.calls.every((c) => !c[1]?.method)).toBe(true);
  await user.click(screen.getByRole("radio", { name: /原理/ }));
  await user.type(screen.getByRole("textbox", { name: "已有基础" }), "写过脚本");
  await user.click(screen.getByRole("button", { name: "提交并继续" }));
  await waitFor(() => expect(fetcher.mock.calls.filter((c) => c[1]?.method === "POST")).toHaveLength(2));
  const posts = fetcher.mock.calls.filter((c) => c[1]?.method === "POST");
  expect(posts[0][0]).toContain("/questions/request-1/answer");
  expect(JSON.parse(posts[0][1]!.body as string)).toEqual({ answers: { depth: { answers: ["原理"] }, background: { answers: ["写过脚本"] } } });
  expect(JSON.parse(posts[1][1]!.body as string)).toEqual({ resume: true, resume_question_id: question.request_id });
});

it.each([true, false])("keeps saved answers resumable without automatically running on replay or unavailable model (%s)", async (replayed) => {
  const fetcher = setup(replayed, replayed);
  const user = userEvent.setup();
  render(<BookWorkspace bookId={bookId} onHome={() => {}} onSelectChapter={() => {}} />);
  await user.type(await screen.findByRole("textbox", { name: "已有基础" }), "写过脚本");
  await user.click(screen.getByRole("button", { name: "提交并继续" }));
  expect(await screen.findByText("已回答")).toBeInTheDocument();
  expect(fetcher.mock.calls.filter((c) => c[1]?.method === "POST")).toHaveLength(1);
});

it("persists custom answer drafts across refresh without submitting and retains them on failure", async () => {
  const fetcher = setup();
  const user = userEvent.setup();
  const mount = () => render(<BookWorkspace bookId={bookId} onHome={() => {}} onSelectChapter={() => {}} />);
  const first = mount();
  await user.click((await screen.findAllByRole("radio", { name: "自己填写" }))[0]);
  await user.type(screen.getByRole("textbox", { name: "学习深度" }), "做出自己的项目");
  await user.type(screen.getByRole("textbox", { name: "已有基础" }), "写过脚本");
  first.unmount();
  mount();
  expect(await screen.findByRole("textbox", { name: "学习深度" })).toHaveValue("做出自己的项目");
  expect(screen.getByRole("textbox", { name: "已有基础" })).toHaveValue("写过脚本");
  expect(fetcher.mock.calls.every((c) => !c[1]?.method)).toBe(true);
  fetcher.mockImplementation(async (url: string, init?: RequestInit) => init?.method ? response({}, 503)
    : response(url.endsWith("/messages") ? messagePage : url.endsWith("/execution") ? { turn: null, pending: true, can_resume: false, pending_question: question } : book));
  await user.click(screen.getByRole("button", { name: "提交并继续" }));
  expect(await screen.findByRole("alert")).toBeInTheDocument();
  expect(screen.getByRole("textbox", { name: "学习深度" })).toHaveValue("做出自己的项目");
});
