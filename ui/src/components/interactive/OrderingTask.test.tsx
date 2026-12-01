import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { renderWithRuntime } from "../../test/render-with-runtime";
import { OrderingTask } from "./OrderingTask";

describe("OrderingTask", () => {
  it("can be completed with accessible move buttons instead of drag only", async () => {
    const user = userEvent.setup();
    renderWithRuntime(
      <OrderingTask
        prompt="排列一次科学检验的步骤"
        interaction_id="order-01"
        items={[
          { id: "observe", label: "观察现象" },
          { id: "conclude", label: "形成结论" },
          { id: "test", label: "检验假设" },
        ]}
      />,
      {
        assessment: {
          "order-01": {
            kind: "ordering",
            correct_item_ids: ["observe", "test", "conclude"],
            explanation: "先观察，再检验，最后形成结论。",
          },
        },
      },
    );

    const list = screen.getByRole("list", { name: "当前顺序" });
    await user.click(within(list).getByRole("button", { name: "上移 检验假设" }));

    expect(within(list).getAllByRole("listitem").map((item) => item.textContent)).toEqual([
      expect.stringContaining("观察现象"),
      expect.stringContaining("检验假设"),
      expect.stringContaining("形成结论"),
    ]);

    await user.click(screen.getByRole("button", { name: "提交顺序" }));
    expect(screen.getByText("顺序正确")).toBeInTheDocument();
  });
});
