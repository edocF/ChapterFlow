import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { CreateTaskPage } from "./CreateTaskPage";

describe("CreateTaskPage", () => {
  it("moves from a learning goal through focused diagnostic questions", async () => {
    const user = userEvent.setup();
    const onStart = vi.fn();
    render(<CreateTaskPage onStart={onStart} onBack={() => undefined} />);

    await user.type(screen.getByLabelText("你想学什么？"), "宏观经济学");
    await user.type(screen.getByLabelText("学到什么程度算成功？"), "能解释新闻中的通胀与利率变化");
    await user.click(screen.getByRole("button", { name: "开始判断当前状态" }));

    expect(screen.getByRole("heading", { name: "先了解你现在的位置" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "了解一些基本概念" }));
    await user.click(screen.getByRole("button", { name: "能跟着例子分析" }));

    expect(screen.getByRole("heading", { name: "第一章从这里开始" })).toBeInTheDocument();
    expect(screen.getByText("宏观经济学")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "进入第一章" }));
    expect(onStart).toHaveBeenCalledTimes(1);
  });
});
