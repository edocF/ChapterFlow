import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { LearningEventDraft } from "../../chapter/LearningRuntime";
import { renderWithRuntime } from "../../test/render-with-runtime";
import { ChoiceQuestion } from "./ChoiceQuestion";
import { Hint } from "./Hint";
import { ShortAnswer } from "./ShortAnswer";

describe("ChoiceQuestion", () => {
  it("waits for explicit submission, explains the result, and records evidence", async () => {
    const user = userEvent.setup();
    const events: LearningEventDraft[] = [];
    renderWithRuntime(
      <ChoiceQuestion
        prompt="收入提高会导致什么？"
        selection="single"
        options={[
          { id: "a", label: "沿原曲线移动" },
          { id: "b", label: "需求曲线移动" },
        ]}
        interaction_id="choice-01"
      />,
      {
        assessment: {
          "choice-01": {
            kind: "choice",
            correct_option_ids: ["b"],
            explanation: "收入是曲线外部条件，因此移动的是曲线本身。",
          },
        },
        onEvent: (event) => events.push(event),
      },
    );

    await user.click(screen.getByRole("radio", { name: "需求曲线移动" }));
    expect(screen.queryByText("回答正确")).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "提交答案" }));

    expect(screen.getByText("回答正确")).toBeInTheDocument();
    expect(screen.getByText("收入是曲线外部条件，因此移动的是曲线本身。")).toBeInTheDocument();
    expect(events.map((event) => event.type)).toEqual([
      "answer_changed",
      "answer_submitted",
      "answer_evaluated",
    ]);
    expect(events.at(-1)).toMatchObject({ interaction_id: "choice-01", attempt: 1, payload: { correct: true } });
  });

  it("records hint use and keeps the first attempt when retrying", async () => {
    const user = userEvent.setup();
    const events: LearningEventDraft[] = [];
    renderWithRuntime(
      <>
        <Hint interaction_id="choice-02" label="给我一个提示" content="想一想哪个条件来自曲线外部。" />
        <ChoiceQuestion
          prompt="收入提高会导致什么？"
          selection="single"
          options={[
            { id: "a", label: "沿原曲线移动" },
            { id: "b", label: "需求曲线移动" },
          ]}
          interaction_id="choice-02"
        />
      </>,
      {
        assessment: {
          "choice-02": {
            kind: "choice",
            correct_option_ids: ["b"],
            explanation: "收入会移动需求曲线。",
            allow_retry: true,
          },
        },
        onEvent: (event) => events.push(event),
      },
    );

    await user.click(screen.getByRole("button", { name: "给我一个提示" }));
    expect(screen.getByText("想一想哪个条件来自曲线外部。")).toBeInTheDocument();

    await user.click(screen.getByRole("radio", { name: "沿原曲线移动" }));
    await user.click(screen.getByRole("button", { name: "提交答案" }));
    await user.click(screen.getByRole("button", { name: "再试一次" }));

    expect(events.some((event) => event.type === "hint_opened")).toBe(true);
    expect(events.find((event) => event.type === "answer_evaluated")).toMatchObject({
      attempt: 1,
      payload: { correct: false, hint_used: true },
    });
    expect(events.find((event) => event.type === "retry_started")).toMatchObject({ attempt: 2 });
  });
});

describe("ShortAnswer", () => {
  it("submits open text for later verification without inventing a score", async () => {
    const user = userEvent.setup();
    const events: LearningEventDraft[] = [];
    renderWithRuntime(
      <ShortAnswer
        prompt="用一句话解释两种移动的区别。"
        interaction_id="short-01"
        min_length={8}
      />,
      { onEvent: (event) => events.push(event) },
    );

    await user.type(screen.getByRole("textbox"), "价格改变是沿曲线移动，外部条件改变是曲线移动。 ");
    await user.click(screen.getByRole("button", { name: "提交回答" }));

    expect(screen.getByText("已提交，系统会结合后续表现进一步验证")).toBeInTheDocument();
    expect(events.at(-1)).toMatchObject({
      type: "answer_submitted",
      interaction_id: "short-01",
      payload: { evaluation: "pending" },
    });
  });
});
