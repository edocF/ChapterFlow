import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { BookWorkspace } from "../../pages/BookWorkspace";
import { book, bookId, chapter, chapterSummary, messagePage, response, turn } from "../../test/transport-fakes";

afterEach(() => { vi.unstubAllGlobals(); localStorage.clear(); });

function setup(syncFails: boolean, extraFeedback = {}) {
  const fetcher = vi.fn(async (url: string, init?: RequestInit) => {
    if (url.endsWith("/events")) {
      const batch = JSON.parse(init?.body as string);
      return syncFails ? response({}, 503) : response({ input_id: batch.input_id, accepted_event_ids: ["pending-id"], inserted_count: 1, replayed: false });
    }
    if (url.endsWith("/messages")) return response(messagePage);
    if (url.endsWith("/execution")) return response({ turn: null, pending: false, can_resume: false });
    if (url.includes("/chapters/")) return response(chapter);
    if (url.includes("/learning-feedback")) return response({ chapter_id: chapter.chapter_id, chapter_version: 1,
      chapter_title: chapter.title, through_seq: 4, book_revision: 1, is_current_version: true, event_count: 0,
      invalid_event_count: 0, observations: [], feedback: [], coverage: { truncated: false, text_truncated: false,
        omitted_interactions: 0, omitted_submissions: 0, omitted_feedback: 0 }, ...extraFeedback });
    if (url.endsWith("/turns")) return response(turn("completed", "完成"), 202);
    return response({ ...book, book_revision: 1, chapters: [chapterSummary] });
  });
  localStorage.setItem(`chapterflow.book-events.${bookId}.attempt`, JSON.stringify({ created: 1,
    batch: { input_id: "batch-1", events: [{ event_id: "pending-id" }] } }));
  vi.stubGlobal("fetch", fetcher);
  render(<BookWorkspace bookId={bookId} onHome={() => {}} onSelectChapter={() => {}} />);
  return fetcher;
}

it("does not start generation on refresh and posts the exact feedback reference after sync", async () => {
  const fetcher = setup(false);
  const button = await screen.findByRole("button", { name: "结合反馈生成下一章" });
  expect(fetcher.mock.calls.some(([url]) => url.endsWith("/turns"))).toBe(false);
  await userEvent.click(button);
  await waitFor(() => expect(fetcher.mock.calls.some(([url]) => url.endsWith("/turns"))).toBe(true));
  const calls = fetcher.mock.calls;
  const i = calls.findIndex(([url]) => url.endsWith("/turns"));
  expect(calls.slice(0, i).some(([url]) => url.includes("/learning-feedback"))).toBe(true);
  expect(calls.slice(0, i).some(([url]) => url.endsWith("/events"))).toBe(true);
  expect(JSON.parse(calls[i][1]!.body as string)).toMatchObject({ required_output: "book", chapter_action: "append_one",
    expected_book_revision: 1, learning_feedback: { chapter_id: chapter.chapter_id, chapter_version: 1, through_seq: 4 } });
});

it("retains unsynced events and does not start when saving feedback fails", async () => {
  const fetcher = setup(true);
  await userEvent.click(await screen.findByRole("button", { name: "结合反馈生成下一章" }));
  expect(await screen.findByText("学习记录尚未同步，请同步成功后再提交。")).toBeInTheDocument();
  expect(fetcher.mock.calls.some(([url]) => url.endsWith("/turns"))).toBe(false);
  expect(localStorage.getItem(`chapterflow.book-events.${bookId}.attempt`)).not.toBeNull();
});

it("handles malformed legacy answer values and reports omitted submissions accurately", async () => {
  setup(false, { event_count: 12, observations: [{ interaction_id: "q1", question: "旧答案", submission_count: 1,
    correct_count: 0, incorrect_count: 0, invalid_count: 1, ungraded_count: 0, hint_count: 0, retry_count: 0,
    submissions: [{ seq: 1, attempt: 1, answer: { selected: [{ toString: null }] }, evaluation: "invalid" }] }] });
  await userEvent.click(await screen.findByText("查看本次参考的作答和反馈"));
  expect(screen.getByText("无可读答案")).toBeVisible();
});

it("does not infer that the learner never answered when all submissions were omitted", async () => {
  setup(false, { event_count: 12, coverage: { truncated: true, text_truncated: false, omitted_interactions: 2,
    omitted_submissions: 12, omitted_feedback: 0 } });
  expect(await screen.findByText(/12 次提交/)).toBeInTheDocument();
  expect(screen.queryByText(/暂无已提交作答/)).not.toBeInTheDocument();
});
