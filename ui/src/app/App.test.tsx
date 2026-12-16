import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { DemoApp as App } from "./DemoApp";

describe("App", () => {
  it("renders the full chapter workspace and records interaction evidence", async () => {
    const user = userEvent.setup();
    render(<App />);

    await user.click(screen.getByRole("button", { name: "需求曲线" }));
    await user.click(screen.getByRole("button", { name: "看懂一条需求曲线的两种变化" }));
    expect(screen.getByRole("heading", { level: 1, name: "看懂一条需求曲线的两种变化" })).toBeInTheDocument();
    const question = screen.getByRole("region", { name: "天气突然变热，冰淇淋需求发生什么变化？" });
    await user.click(within(question).getByRole("radio", { name: "需求曲线整体向右移动" }));
    await user.click(within(question).getByRole("button", { name: "提交答案" }));

    expect(within(question).getByText("回答正确")).toBeInTheDocument();
    expect(screen.getByText("已记录 1 条学习证据")).toBeInTheDocument();
  });

  it("opens progress and preserves a clear pause point", async () => {
    const user = userEvent.setup();
    render(<App />);

    await user.click(screen.getByRole("button", { name: "需求曲线" }));
    await user.click(screen.getByRole("button", { name: "看懂一条需求曲线的两种变化" }));
    await user.click(screen.getByRole("button", { name: "查看学习进度" }));
    expect(screen.getByRole("heading", { name: "学习路线" })).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "返回当前章节" }));
    await user.click(screen.getByRole("button", { name: "今天先到这里" }));
    expect(screen.getByRole("status")).toHaveTextContent("进度已保存");
    expect(screen.getByText("下次将从“判断曲线为什么移动”继续")).toBeInTheDocument();
  });
});
