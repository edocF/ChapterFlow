import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { renderWithRuntime } from "../../test/render-with-runtime";
import { MatchingTask } from "./MatchingTask";

describe("MatchingTask", () => {
  it("uses labeled selects so matching works without dragging", async () => {
    const user = userEvent.setup();
    renderWithRuntime(
      <MatchingTask
        prompt="匹配术语与含义"
        interaction_id="match-01"
        left={[
          { id: "price", label: "价格变化" },
          { id: "income", label: "收入变化" },
        ]}
        right={[
          { id: "along", label: "沿曲线移动" },
          { id: "shift", label: "曲线本身移动" },
        ]}
      />,
      {
        assessment: {
          "match-01": {
            kind: "matching",
            correct_pairs: { price: "along", income: "shift" },
            explanation: "价格影响曲线上的位置，收入影响整条曲线。",
          },
        },
      },
    );

    await user.selectOptions(screen.getByRole("combobox", { name: "为 价格变化 选择匹配项" }), "along");
    await user.selectOptions(screen.getByRole("combobox", { name: "为 收入变化 选择匹配项" }), "shift");
    await user.click(screen.getByRole("button", { name: "提交配对" }));

    expect(screen.getByText("配对正确")).toBeInTheDocument();
  });
});
