import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";
import { LearningRuntimeProvider, useLearningRuntime } from "./LearningRuntime";
import { ChapterFeedback } from "../components/interactive/ChapterFeedback";
import { ShortAnswer } from "../components/interactive/ShortAnswer";

function SaveAndEmit() {
  const runtime = useLearningRuntime();
  return <button onClick={() => { runtime.saveDraft("q", { text: "保留我的输入" }); runtime.emit("chapter_feedback_submitted", "q", 1, { comment: "反馈" }); }}>保存并提交</button>;
}
it("reports unavailable draft storage without preventing learning event delivery", async () => {
  const stored = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("quota"); });
  const onEvent = vi.fn(), failed = vi.fn();
  try {
    render(<LearningRuntimeProvider chapterId="chapter" chapterVersion={1} assessment={{}} onEvent={onEvent} onStorageError={failed}><SaveAndEmit /></LearningRuntimeProvider>);
    await userEvent.click(screen.getByRole("button", { name: "保存并提交" }));
    await waitFor(() => expect(failed).toHaveBeenCalled());
    expect(onEvent).toHaveBeenCalledWith(expect.objectContaining({ type: "chapter_feedback_submitted", payload: { comment: "反馈" } }));
  } finally { stored.mockRestore(); }
});

it("keeps interaction drafts scoped to the actual book and chapter version", async () => {
  const first = render(<LearningRuntimeProvider chapterId="chapter" chapterVersion={1} draftScope="book:chapter:v1" assessment={{}} onEvent={() => {}}><ShortAnswer prompt="解释" interaction_id="q" /></LearningRuntimeProvider>);
  await userEvent.type(screen.getByRole("textbox"), "旧版本的回答");
  first.unmount();
  render(<LearningRuntimeProvider chapterId="chapter" chapterVersion={2} draftScope="book:chapter:v2" assessment={{}} onEvent={() => {}}><ShortAnswer prompt="解释" interaction_id="q" /></LearningRuntimeProvider>);
  expect(screen.getByRole("textbox")).toHaveValue("");
});

it("keeps overlong feedback editable and allows a corrected submission", async () => {
  const onEvent = vi.fn();
  render(<LearningRuntimeProvider chapterId="chapter" chapterVersion={1} assessment={{}} onEvent={onEvent}><ChapterFeedback interaction_id="reflection" /></LearningRuntimeProvider>);
  await userEvent.click(screen.getByRole("button", { name: "难度合适" }));
  const input = screen.getByRole("textbox", { name: "还想告诉 Agent 什么？" });
  fireEvent.change(input, { target: { value: "学".repeat(3000) } });
  await userEvent.click(screen.getByRole("button", { name: "提交章节反馈" }));
  expect(onEvent).not.toHaveBeenCalled();
  expect(input).toBeEnabled();
  expect(screen.getByRole("alert")).toHaveTextContent("过长");
  fireEvent.change(input, { target: { value: "多给一个例子" } });
  await userEvent.click(screen.getByRole("button", { name: "提交章节反馈" }));
  expect(onEvent).toHaveBeenCalledTimes(1);
  expect(onEvent.mock.calls[0][0].payload.comment).toBe("多给一个例子");
});
