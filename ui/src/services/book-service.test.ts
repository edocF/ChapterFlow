import { afterEach, expect, it, vi } from "vitest";
import { getChapter, recoverBook, startBookTurn, resumeBookTurn, updateGoal } from "./book-service";
import { book, bookId, messagePage, response, turn } from "../test/transport-fakes";

afterEach(() => { vi.unstubAllGlobals(); localStorage.clear(); });

it("restores empty books and pending work without starting or resuming it", async () => {
  const fetcher = vi.fn().mockImplementation(async (url: string) => response(url.endsWith("/messages") ? messagePage
    : url.endsWith("/execution") ? { turn: null, pending: true, can_resume: true } : book));
  vi.stubGlobal("fetch", fetcher);
  const result = await recoverBook(bookId);
  expect(result.book.chapters).toEqual([]);
  expect(result.execution.pending).toBe(true);
  expect(fetcher.mock.calls.every((call) => !call[1]?.method)).toBe(true);
});

it("sends exact chat, generation and resume bodies and never changes a stale goal automatically", async () => {
  const fetcher = vi.fn().mockImplementation(async () => response(turn(), 202));
  vi.stubGlobal("fetch", fetcher);
  await startBookTurn(bookId, { message: "聊聊" });
  await startBookTurn(bookId, { message: "生成", required_output: "book" });
  await resumeBookTurn(bookId);
  expect(fetcher.mock.calls.map((call) => JSON.parse(call[1].body))).toEqual([
    { message: "聊聊" }, { message: "生成", required_output: "book" }, { resume: true }]);
  fetcher.mockResolvedValue(response({ detail: { code: "revision_conflict" } }, 409));
  await expect(updateGoal(bookId, { content: "新", expected_revision: "old" })).rejects.toMatchObject({ status: 409 });
  expect(fetcher).toHaveBeenCalledTimes(4);
});

it("retains ambiguous submissions rather than resending or guessing acceptance", async () => {
  const fetcher = vi.fn().mockRejectedValue(new TypeError("lost"));
  vi.stubGlobal("fetch", fetcher);
  await expect(startBookTurn(bookId, { message: "生成", required_output: "book" })).rejects.toMatchObject({ code: "submission_unconfirmed" });
  expect(fetcher.mock.calls.filter((call) => call[1]?.method === "POST")).toHaveLength(1);
  expect(localStorage.getItem(`chapterflow.book-submission.${bookId}`)).not.toBeNull();
});

it("rejects corrupt formal chapters rather than substituting demo data", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(response({ chapter_id: "bad" })));
  await expect(getChapter(bookId, "bad", 1)).rejects.toMatchObject({ code: "invalid_chapter" });
});
