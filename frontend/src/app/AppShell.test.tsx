import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { AppShell } from "./AppShell";

describe("AppShell", () => {
  it("keeps the learning context around the reading canvas", () => {
    render(
      <AppShell
        title="理解供需变化"
        left={<div>路线内容</div>}
        main={<article>章节正文</article>}
        right={<div>掌握状态</div>}
        composer={<label>向 Agent 提问<input /></label>}
      />,
    );

    expect(screen.getByRole("banner")).toHaveTextContent("ChapterFlow");
    expect(screen.getByRole("complementary", { name: "学习路线" })).toHaveTextContent("路线内容");
    expect(screen.getByRole("main")).toHaveTextContent("章节正文");
    expect(screen.getByRole("complementary", { name: "学习上下文" })).toHaveTextContent("掌握状态");
    expect(screen.getByRole("region", { name: "章节交流" })).toHaveTextContent("向 Agent 提问");
  });

  it("lets the reader collapse both context rails independently", async () => {
    const user = userEvent.setup();
    render(
      <AppShell title="章节" left="路线" main="正文" right="上下文" composer="提问" />,
    );

    const leftToggle = screen.getByRole("button", { name: "收起学习路线" });
    const rightToggle = screen.getByRole("button", { name: "收起学习上下文" });

    await user.click(leftToggle);
    expect(leftToggle).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByRole("complementary", { name: "学习路线" })).not.toBeInTheDocument();
    expect(screen.getByRole("complementary", { name: "学习上下文" })).toBeInTheDocument();

    await user.click(rightToggle);
    expect(rightToggle).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByRole("complementary", { name: "学习上下文" })).not.toBeInTheDocument();
  });

  it("starts with both drawers closed in a narrow reading window", () => {
    window.innerWidth = 600;
    render(<AppShell title="章节" left="路线" main="正文" right="上下文" composer="提问" />);

    expect(screen.getByRole("button", { name: "展开学习路线" })).toHaveAttribute("aria-expanded", "false");
    expect(screen.getByRole("button", { name: "展开学习上下文" })).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByRole("complementary")).not.toBeInTheDocument();
    expect(screen.getByRole("main")).toHaveTextContent("正文");
  });
});
