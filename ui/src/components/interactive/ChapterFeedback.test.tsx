import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { LearningEventDraft } from "../../chapter/LearningRuntime";
import { renderWithRuntime } from "../../test/render-with-runtime";
import { ChapterFeedback } from "./ChapterFeedback";
import { ConfidenceCheck } from "./ConfidenceCheck";

describe("chapter reflection", () => {
  it("records confidence, difficulty, and free feedback as separate evidence", async () => {
    const user = userEvent.setup();
    const events: LearningEventDraft[] = [];
    renderWithRuntime(
      <>
        <ConfidenceCheck interaction_id="confidence-01" prompt="你有多大把握？" />
        <ChapterFeedback interaction_id="feedback-01" prompt="这一章感觉怎么样？" />
      </>,
      { onEvent: (event) => events.push(event) },
    );

    await user.click(screen.getByRole("radio", { name: "4，比较有把握" }));
    await user.click(screen.getByRole("button", { name: "难度合适" }));
    await user.type(screen.getByRole("textbox"), "例子很清楚，希望下一章多一点迁移练习。");
    await user.click(screen.getByRole("button", { name: "提交章节反馈" }));

    expect(events).toEqual(expect.arrayContaining([
      expect.objectContaining({ type: "confidence_submitted", payload: { value: 4 } }),
      expect.objectContaining({
        type: "chapter_feedback_submitted",
        payload: {
          difficulty: "just_right",
          comment: "例子很清楚，希望下一章多一点迁移练习。",
        },
      }),
    ]));
    expect(screen.getByText("反馈已记录")).toBeInTheDocument();
  });
});
