import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { SafeMarkdown } from "./SafeMarkdown";

it("renders fenced code as a labelled copyable code block and keeps inline code inline", () => {
  const view = render(<SafeMarkdown content={'先调用 `print()`。\n\n```python\nprint("hello")\n```'} />);
  expect(screen.getByRole("button", { name: "复制代码" })).toBeInTheDocument();
  expect(screen.getByText("python")).toBeInTheDocument();
  expect(view.container.querySelector("pre code")?.textContent).toContain('print("hello")');
  expect(view.container.querySelector("p code")?.textContent).toBe("print()");
});

it("renders GFM tables, single-newline breaks, and inline/display KaTeX math", () => {
  const md = [
    "第一行\n第二行",
    "",
    "| 指标 | 说明 |",
    "| --- | --- |",
    "| $E = mc^2$ | 质能方程 |",
    "",
    "行内公式：\\(a^2 + b^2 = c^2\\)",
    "",
    "\\[",
    "\\sum_{i=1}^{n} x_i",
    "\\]",
  ].join("\n");
  const view = render(<SafeMarkdown content={md} />);
  expect(view.container.querySelector("br")).not.toBeNull();
  expect(view.container.querySelector(".markdown-table-wrap table")).not.toBeNull();
  expect(view.container.querySelectorAll(".katex").length).toBeGreaterThanOrEqual(3);
  expect(view.container.querySelector(".katex-display")).not.toBeNull();
});
