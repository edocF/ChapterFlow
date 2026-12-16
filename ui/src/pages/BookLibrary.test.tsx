import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { BookLibrary } from "./BookLibrary";
import { book, bookId, response } from "../test/transport-fakes";

afterEach(() => vi.unstubAllGlobals());
it("creates a real zero-chapter book with only a title and opens chat directly", async () => {
  const fetcher = vi.fn().mockImplementation(async (_url, init) => response(init?.method === "POST" ? book : { books: [], warnings: [] }));
  vi.stubGlobal("fetch", fetcher);
  const open = vi.fn();
  render(<BookLibrary onOpen={open} onDemo={() => {}} />);
  await userEvent.click(await screen.findByRole("button", { name: "创建第一本书" }));
  expect(screen.queryByRole("textbox", { name: "学习目标" })).not.toBeInTheDocument();
  await userEvent.type(screen.getByRole("textbox", { name: "书名" }), "异步入门");
  await userEvent.click(screen.getByRole("button", { name: "创建并开始对话" }));
  expect(open).toHaveBeenCalledWith(bookId);
  expect(JSON.parse(fetcher.mock.calls.find((call) => call[1]?.method === "POST")![1].body)).toEqual({ title: "异步入门" });
  expect(screen.queryByText("状态判断 · 1 / 2")).not.toBeInTheDocument();
});
